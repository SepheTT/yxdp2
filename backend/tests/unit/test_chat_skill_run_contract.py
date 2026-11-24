from tests.support import test_env  # noqa: F401
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import patch

from app.services.chat_message_adapter import core_to_ui_messages, build_core_messages_for_llm
from app.services.skill_run_card_presentation import present_card
from app.services import agent_runtime_phase6_host_service as host


class ChatSkillRunContract(unittest.TestCase):
    def test_ui_request_card_are_bidirectional_merge_boundaries_including_tools(self):
        for kind, role in [('skill_run_request', 'user'), ('skill_run_card', 'assistant')]:
            rows = [dict(message_id=str(i), role=role, message_type=t, content='text')
                    for i, t in enumerate(['text', kind, 'text'])]
            ui = core_to_ui_messages(rows)
            self.assertEqual(len(ui), 3)
            self.assertEqual(ui[1]['messageType'], kind)
            tool = dict(message_id='t', role='assistant', message_type='tool_call', content='',
                        tool_name='list_skills', tool_args_json='{}', tool_call_id='t')
            self.assertEqual(len(core_to_ui_messages([rows[1], tool])), 2)

    def test_host_messages_never_enter_llm_history_or_artifact_summarizer(self):
        rows = [dict(role='user', message_type='text', content='new question'),
                dict(role='user', message_type='skill_run_request', content='PRIVATE ORIGINAL'),
                dict(role='assistant', message_type='skill_run_card', content='PRIVATE CARD', artifact_json='{}')]
        with patch('app.services.chat_artifact_service.artifact_to_summary') as summarize:
            history = build_core_messages_for_llm('', rows, '')
        self.assertEqual([m for m in history if m['content']], [dict(role='user', content='new question')])
        summarize.assert_not_called()

    def card(self, report=None, completion=None, **kwargs):
        detail = dict(run_id='run', status='success', analysis_result=dict(output_object=report or {}),
                      result_completion=completion or {}, **kwargs)
        return present_card(None, dict(link_id='link'), detail, current_user=None)

    def test_check_unfinished_counts_explicit_units_not_pending_explanations(self):
        report = dict(schema_version='check_items/v1', items=[
            dict(check_label='issue1', conclusion_code='issue'), dict(check_label='issue2', conclusion_code='issue'),
            dict(check_label='issue3', conclusion_code='issue'), dict(origin='host_missing', conclusion_code='not_checked'),
            dict(completion_state='not_checked'), dict(completion_state='manual_required')])
        card = self.card(report, dict(issue_count=3, manual_count=1, coverage_known=True, pending=[{}, {}, {}, {}, {}]))
        self.assertEqual(card['counts']['unfinished'], 2)
        self.assertEqual(len(card['issues_preview']), 2)
        self.assertEqual(card['issues_preview'][1]['title'], 'issue2')

    def test_noncheck_and_missing_results_do_not_fabricate_zero_stats(self):
        self.assertIsNone(self.card()['counts'])
        self.assertIsNone(self.card(completion=dict(state='incomplete'))['counts'])
        missing = self.card(skill_version_snapshot={'output_schema_json': '{"result_contract":{"schema_version":"check_items/v1"}}'})
        self.assertEqual(missing['counts']['issues'], None)
        self.assertFalse(missing['counts']['coverage_known'])

    def test_formal_card_keeps_report_status_facts_without_inference(self):
        facts = dict(kind='check', state='incomplete', has_issues=True, needs_manual=False, can_claim_clear=False)
        self.assertEqual(self.card(result_status_facts=facts)['result_status_facts'], facts)
        self.assertNotIn('result_status_facts', self.card(completion=dict(issue_count=1)))

    def test_coverage_unknown_success_does_not_claim_clear(self):
        c = self.card(dict(schema_version='check_items/v1', items=[]),
                      dict(state='coverage_unknown', coverage_known=False, issue_count=0, manual_count=0))
        self.assertEqual(c['progress_label'], '已完成')
        self.assertEqual(c['coverage_note'], '尚无法确认是否全部查完，请查看完整报告。')
        self.assertFalse(c['counts']['coverage_known'])

    def test_failed_card_retains_failure_reason_and_existing_report_recovery(self):
        for report, completion in [(None, {}),
                (dict(schema_version='check_items/v1', items=[]), dict(state='coverage_unknown', label='覆盖未确认'))]:
            card = present_card(None, dict(link_id='link'), dict(run_id='run', status='failed',
                primary_skill_id='skill', error='运行因服务中断而终止\n请重新运行',
                analysis_result=dict(output_object=report), result_completion=completion), current_user=None)
            self.assertEqual(card['progress_label'], '运行失败')
            self.assertEqual(card['failure_summary'], '运行因服务中断而终止\n请重新运行')
            self.assertEqual(card['report_href'], '/skill-runs/run')
            self.assertTrue(card['can_rerun'])
            self.assertFalse(card['can_continue'])
            self.assertIsNone(card['counts'])
            self.assertEqual(card['issues_preview'], [])

    def test_author_card_uses_the_report_pages_merged_manual_group(self):
        from app.services.skill_result_view_service import author_view, completion_view, with_run_warnings
        report = dict(encounter_ref={'version_id': 'v'}, facts=[], issues=[], ledger_status='not_applicable')
        completion = dict(state='complete', label='已完成，需人工 3 项', coverage_known=False,
            manual_count=3, issue_count=0, pending=[], stop_reasons=[],
            manual=[dict(label='依据缺口', reason=f'缺少记载 {i}', next_step='人工核对') for i in range(3)])
        author = dict(shape=dict(version=1, kind='row', fields=[dict(key='f1', label='结果', type='text')], sections=[], show='all'),
            state='manual_required', reasons=['不能判定没有问题', '按规则需人工判断'],
            notes=['没查全的地方：病历缺少所需记载', '切口需核对', '用药需核对', '时刻需核对', '体重未记载'])
        view = with_run_warnings(completion_view(author_view(author), report, completion=completion),
            ['encounter_ref_filled_by_host', 'facts[2].dimension_unknown_as_other',
             '平台底线规则变化：缺少本次已核对依据的判断改为需人工。'])
        manual = [i['text'] for i in view['attention'] if i['group'] == 'manual']
        # Host-side repairs (filled encounter ref, unknown fact dimension) are silent, not an unexplained notice.
        self.assertEqual(len(manual), 10)
        self.assertFalse(any('未能说明具体原因' in t for t in manual))
        card = self.card(report, completion, result_view=view)
        self.assertEqual(card['counts'], dict(issues=0, manual=len(manual), unfinished=None,
                                             unit='item', coverage_known=False))
        self.assertEqual(card['issues_preview'], [dict(title=t, kind='manual', report_href='/skill-runs/run')
                                                  for t in manual[:2]])
        self.assertIsNotNone(card['coverage_note'])
        self.assertEqual(card['progress_label'], '已完成')

    def test_item_summary_reuses_result_display_even_when_completion_counts_differ(self):
        from app.services.result_display import partition_items
        items = [dict(check_label='需人工一', conclusion_code='manual_required'),
                 dict(check_label='问题一', conclusion_code='issue', completion_state='manual_required'),
                 dict(check_label='需人工二', conclusion_code='no_concern', completion_state='manual_required'),
                 dict(check_label='没查成', conclusion_code='not_checked'),
                 dict(check_label='问题二', conclusion_code='issue')]
        card = self.card(dict(schema_version='check_items/v1', items=items),
                         dict(issue_count=0, manual_count=99))
        _, counts = partition_items(items)
        self.assertEqual(card['counts']['issues'], counts['issue'])
        self.assertEqual(card['counts']['manual'], counts['manual_required'])
        self.assertEqual(card['counts']['unfinished'], counts['not_checked'])
        self.assertEqual([i['title'] for i in card['issues_preview']], ['问题一', '问题二'])

    def test_manual_previews_fill_two_slots_after_issues_for_each_report_kind(self):
        for schema, key, code, title in [('check_items/v1', 'items', 'conclusion_code', 'check_label'),
                                         ('check_runner/v1', 'cells', 'code', 'explanation')]:
            for issue_count in (0, 1):
                with self.subTest(schema=schema, issue_count=issue_count):
                    rows = [{code: 'manual_required', title: f'需核对{i}'} for i in range(3)]
                    rows += [{code: 'issue', title: '问题'}] * issue_count
                    card = self.card(dict(schema_version=schema, **{key: rows}))
                    self.assertEqual([i['kind'] for i in card['issues_preview']],
                                     ['issue', 'manual'] if issue_count else ['manual', 'manual'])
                    self.assertEqual(card['counts']['manual'], 3)

    def test_record_summary_uses_display_fields_and_hides_blocked_issues(self):
        report = dict(encounter_ref={'version_id': 'v'}, facts=[], issues=[
            dict(problem='隐藏', record_evidence_status='blocked'),
            dict(problem='内部标记', display_fields={'problem': '已展示的问题'}, record_evidence_status='partial'),
            dict(problem='需核对', record_evidence_status='verified', evidence_floor_verdict='需人工')])
        card = self.card(report)
        self.assertEqual((card['counts']['issues'], card['counts']['manual']), (1, 1))
        self.assertEqual([i['title'] for i in card['issues_preview']], ['已展示的问题', '需核对'])

    def test_non_success_cards_hide_statistics_and_previews_even_with_a_partial_report(self):
        report = dict(schema_version='check_items/v1', items=[dict(conclusion_code='issue')])
        for status in ('pending', 'queued', 'running', 'retrying', 'cancelling', 'failed', 'cancelled', 'stopped'):
            with self.subTest(status=status):
                card = present_card(None, dict(link_id='l'), dict(run_id='r', status=status,
                    analysis_result=dict(output_object=report)), current_user=None)
                self.assertIsNone(card['counts'])
                self.assertIsNone(card['coverage_note'])
                self.assertEqual(card['issues_preview'], [])

    def test_failed_card_keeps_the_entire_original_error_and_stage(self):
        error = 'RuntimeError: ' + 'original line\n' * 40
        card = present_card(None, dict(link_id='l'), dict(run_id='r', status='failed',
            error=error, error_stage='execute'), current_user=None)
        self.assertEqual(card['failure_summary'], error)
        self.assertEqual(card['failure_stage'], 'execute')

    def test_batch_cards_use_report_buckets_and_hide_stats_until_success(self):
        rows = [dict(bucket='manual', summary='需核对', execution_status='success',
                     result_completion=dict(issue_count=2, manual_count=3)),
                dict(bucket='not_finished', summary='未完成', execution_status='failed',
                     result_completion=dict(issue_count=1, manual_count=2))]
        detail = dict(run_id='run', status='success', analysis_result=dict(batch_check_summary={'kind': 'encounter_batch_summary_v1'}))
        actor = SimpleNamespace(user_id='u', role='member')
        with patch('app.services.skill_result_view_service.batch_rows', return_value=(rows, None)):
            card = present_card(None, dict(link_id='l'), detail, current_user=actor)
            self.assertEqual(card['counts']['issues'], 0)
            self.assertEqual(card['counts']['manual'], 1)
            self.assertEqual(card['counts']['unfinished'], 1)
            self.assertEqual(card['issues_preview'], [dict(title='需核对', kind='manual', report_href='/skill-runs/run')])
            for status in ('queued', 'running', 'failed', 'cancelled'):
                with self.subTest(status=status):
                    card = present_card(None, dict(link_id='l'), dict(detail, status=status), current_user=actor)
                    self.assertIsNone(card['counts'])
                    self.assertEqual(card['issues_preview'], [])

    def test_card_api_uses_the_frontend_success_data_error_envelope(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.api.deps import get_current_user
        from app.api.v1 import chat as api
        from app.services import chat_skill_run_service as service
        card = dict(schema='chat_skill_run_card/v1', link_id='…', run_id='…',
            title='围手术期抗菌药物预防用药检查（单份住院病历）', status='failed', result_kind='other',
            counts=None, issues_preview=[], progress_label='运行失败', report_href='/skill-runs/…',
            can_export=False, can_cancel=False, can_continue=False)
        app = FastAPI()
        app.include_router(api.router, prefix='/api/v1')
        app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(user_id='synthetic')
        with patch.object(api, 'get_conn', return_value=nullcontext(None)), \
                patch.object(service, 'project_chat_run_card', return_value=card), TestClient(app) as client:
            response = client.get('/api/v1/chat/sessions/session/skill-runs/run/card')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), dict(success=True, data=card, error=None))
        self.assertEqual(response.headers['cache-control'], 'private, no-store')

    def test_card_api_preserves_access_and_transient_status_without_leaking_details(self):
        from fastapi import FastAPI, HTTPException
        from fastapi.testclient import TestClient
        from app.api.deps import get_current_user
        from app.api.v1 import chat as api
        from app.services import chat_skill_run_service as service
        from app.services.skill_run_router_service import SkillRunRouteError
        from app.services.skill_result_view_service import ResultViewError
        app = FastAPI()
        app.include_router(api.router, prefix='/api/v1')
        app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(user_id='synthetic')
        for error_type in (HTTPException, SkillRunRouteError, ResultViewError):
            for status, message in [(403, '当前无权查看此运行'), (404, '此运行不存在或已删除'), (503, '暂时读取失败，请重试')]:
                with self.subTest(error_type=error_type, status=status), \
                        patch.object(api, 'get_conn', return_value=nullcontext(None)), \
                        patch.object(service, 'project_chat_run_card', side_effect=(ResultViewError('private detail', status)
                            if error_type is ResultViewError else error_type(status, 'private detail'))), \
                        TestClient(app) as client:
                    response = client.get('/api/v1/chat/sessions/session/skill-runs/run/card')
                self.assertEqual(response.status_code, status)
                self.assertEqual(response.json()['detail'], message)
                self.assertNotIn('private detail', response.text)

    def test_prepare_mode_has_no_host_selected_child(self):
        self.assertIsNone(host.initial_selected_skill_call(None, dict(state='active', current_round=0,
            frozen_target_json=dict(composer_skill_mode='prepare'))))

    def test_prepare_mode_host_rejects_model_run_skill_even_if_autoselect_enabled(self):
        row = dict(attempt_id='a', state='active', current_round=1,
            frozen_target_json=dict(composer_skill_mode='prepare'), capability_state_json=host.default_capability_state(),
            orchestration_state_json=host.default_orchestration_state(), runtime_counters_json=host.default_runtime_counters())
        with patch.object(host, 'fetch_one', return_value=row), patch.object(host, '_verify_row_hashes'):
            with self.assertRaises(host.AgentHostPolicyError) as error:
                host.reserve_host_tool(None, runtime_run_id='r', attempt_id='a', tool_name='run_skill', args={})
        self.assertEqual(error.exception.code, 'skill_materials_required')

    def test_table_original_selection_is_verified_against_wrapper_frozen_child(self):
        from types import SimpleNamespace
        from app.schemas.skill_runs import ChatRunOrigin
        from app.services import chat_skill_run_service as service
        from fastapi import HTTPException
        origin = ChatRunOrigin(session_id='s', client_request_id='11111111-1111-4111-8111-111111111111',
            user_text='', requested_skill_id='child', requested_version_id='child-pin')
        actor = SimpleNamespace(user_id='u', role='member')
        with patch.object(service, 'chat_skill_launch_supported', return_value=True), \
             patch.object(service, 'load_user', return_value=actor), \
             patch.object(service, '_validate_session'), patch.object(service, 'fetch_one', return_value={'skill_id': 'wrapper'}), \
             patch('app.services.platform_batch_wrapper.platform_batch_wrapper_child', return_value=('child', 'child-pin')), \
             patch('app.services.skill_runtime_policy.resolve_runtime_policy', return_value={'can_run': True, 'version': {'is_published': 1}}), \
             patch('app.services.skill_runtime_policy.enforce_runtime_policy'):
            verified = service.validate_chat_origin(None, origin, actor=actor, requested_skill_id='wrapper',
                requested_version_id='wrapper-pin', launch_kind='table', business_request={})
            self.assertEqual((verified.requested_skill_id, verified.requested_version_id), ('child', 'child-pin'))
            with self.assertRaises(HTTPException):
                service.validate_chat_origin(None, origin, actor=actor, requested_skill_id='wrapper',
                    requested_version_id='wrapper-pin', launch_kind='general', business_request={})
