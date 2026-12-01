"""Run badges use the same authorized and sealed facts on each formal read."""
from tests.support import test_env  # noqa: F401

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from app.core.config import get_settings
from app.core.database import dumps_json, get_conn, loads_json
from app.services import saved_run_status
from app.services.check_items_contract import LABELS, build_check_items_report, freeze, table_declaration
from app.services.common_result_exit_service import seal_submission
from app.services.evidence_floor_service import qualify_item
from app.services.skill_run_router_service import get_skill_run_detail, list_skill_runs, SkillRunRouteError
from tests.support.pg_temp_schema import set_up_temp_pg_schema


class SavedRunStatusPg(TestCase):
    @classmethod
    def setUpClass(cls):
        set_up_temp_pg_schema(cls, prefix='run_status')

    def setUp(self):
        self.actor = dict(user_id=uuid4().hex, role='member', department=None, is_department_head=False)
        self.skill_id, self.check_version, self.text_version = (uuid4().hex for _ in range(3))
        self.now = datetime.now(timezone.utc)
        self.sequence = 0
        self.conn = self.enterContext(get_conn())
        settings = replace(get_settings(), feature_general_engine=True)
        self.enterContext(patch('app.services.skill_run_router_service.get_settings', return_value=settings))
        self.enterContext(patch('app.services.packet_result_recovery_service.schedule_terminal_packet_recovery'))
        self.conn.execute("""INSERT INTO users(user_id, username, password_hash, role, created_at, updated_at)
            VALUES (%s, %s, 'synthetic', 'member', %s, %s)""",
            (self.actor['user_id'], self.actor['user_id'], self.now, self.now))
        self.conn.execute("""INSERT INTO skills(skill_id, skill_name, skill_code, skill_category,
            applicable_review_type, status, created_at, updated_at)
            VALUES (%s, '合成能力', %s, 'general', 'general', 'published', %s, %s)""",
            (self.skill_id, self.skill_id, self.now, self.now))
        for version_id, kind in ((self.check_version, 'table_review_report'), (self.text_version, 'text')):
            self.conn.execute("""INSERT INTO skill_versions(skill_version_id, skill_id, version_label,
                output_schema_json, created_at) VALUES (%s, %s, '1', %s, %s)""",
                (version_id, self.skill_id, dumps_json({'result_contract': {'kind': kind}}), self.now))

    def insert_run(self, *, codes=None, status='success', owner=None, batch=False, bad_seal=False):
        run_id = uuid4().hex
        version_id = self.text_version if codes is None else self.check_version
        inputs = {'input_text': '合成输入', 'input_files': [], 'options': {}}
        if batch:
            inputs['_table_review'] = {'kind': 'user_table_review/v1', 'inputs': {}}
        result = {'output': '合成正文', 'output_object': None, 'trace': {}}
        if codes is not None:
            checks = [dict(check_id=f'c{i}', label='合成检查', instruction='核对合成材料') for i in range(len(codes))]
            contract = table_declaration(checks, description='合成用例')
            ref = dict(item_key='test-row', file_id='test-file', file_hash='test-hash',
                       sheet='原表', row_indices=[7], source_type='spreadsheet')
            snapshot = freeze(contract, {'test-row': {'name': '合成对象'}}, complete=True, generation={},
                context={'general_run_id': run_id, 'table_ref': ref}, version_id=version_id)
            items, findings = {}, {}
            for check, code in zip(contract['checks'], codes):
                if code is None:
                    continue
                key = ('test-row', check['check_id'])
                basis = [dict(role='object_original', document_name='原表', row_no=7, quote='原文')]
                if code == 'issue':
                    basis.append(dict(role='reference_original', document_name='规则', page_no=1, quote='依据'))
                draft = dict(object_id=key[0], check_id=key[1], conclusion_code=code, conclusion=LABELS[code],
                             reason=f'【{LABELS[code]}】合成原因', recommendation='合成建议')
                items[key], findings[key] = qualify_item(draft, check, basis, object_collection='table_objects')
            report, floor = build_check_items_report(snapshot, items, findings)
            result['output_object'] = report
            result['trace']['evidence_floor'] = floor
            seal_submission(result, run_id=run_id, version={'skill_version_id': version_id}, original_input=inputs)
            if bad_seal:
                result['output'] += '篡改'
        self.sequence += 1
        self.conn.execute("""INSERT INTO general_runs(run_id, skill_id, skill_version_id, user_id,
            input_text, status, created_at, inputs_json, output, output_object_json, trace_json,
            completion_summary_json, visibility_scope, run_purpose)
            VALUES (%s, %s, %s, %s, '合成输入', %s, %s, %s, %s, %s, %s, %s, 'user', 'production_review')""",
            (run_id, self.skill_id, version_id, owner or self.actor['user_id'], status,
             self.now + timedelta(seconds=self.sequence), dumps_json(inputs), result['output'],
             dumps_json(result['output_object']), dumps_json({'agent_trace': result['trace']}),
             dumps_json(dict(state='complete', issue_count=999, can_claim_clear=True))))
        return run_id

    def get_list(self, **filters):
        return list_skill_runs(self.conn, skill_id=self.skill_id, **self.actor, **filters)

    def get_detail(self, run_id):
        return get_skill_run_detail(self.conn, run_id, **self.actor)

    def assert_facts(self, run_id, *, kind, state, issues=False, manual=False, clear=False, summary=None):
        expected = dict(kind=kind, state=state, has_issues=issues, needs_manual=manual, can_claim_clear=clear)
        if kind == 'check':
            expected['labels'] = dict(issue='有问题', manual='需人工核对', unfinished='未完成', clear='未见问题')
        if summary:
            expected['summary'] = summary
        row = next(row for row in self.get_list()['items'] if row['run_id'] == run_id)
        expected['status_key'] = saved_run_status.get_run_result_status_key(row['status'], expected)
        self.assertEqual(row['result_status_facts'], expected)
        self.assertEqual(self.get_detail(run_id)['result_status_facts'], expected)

    def test_published_issue_survives_other_item_not_checked(self):
        self.assert_facts(self.insert_run(codes=('issue', None)), kind='check', state='incomplete', issues=True,
                          summary='合成对象 · 合成检查')

    def test_cancelled_ledger_only_promotes_verified_published_issues(self):
        self.assert_facts(self.insert_run(codes=('issue', None), status='cancelled'),
                          kind='check', state='incomplete', issues=True, summary='合成对象 · 合成检查')
        self.assert_facts(self.insert_run(codes=('no_concern', None), status='cancelled'),
                          kind='check', state='incomplete', summary='本次运行已停止')

    def test_clear_and_manual_use_the_validated_items(self):
        self.assert_facts(self.insert_run(codes=('no_concern',)), kind='check', state='complete', clear=True)
        self.assert_facts(self.insert_run(codes=('manual_required',)), kind='check', state='complete', manual=True,
                          summary='合成对象 · 合成检查')

    def test_tampered_seal_cannot_publish_an_issue_or_green_opening(self):
        run_id = self.insert_run(codes=('issue',), bad_seal=True)
        self.assertEqual(self.get_list()['items'][0]['result_status_facts'], dict(kind='check', state='unknown',
            has_issues=False, needs_manual=False, can_claim_clear=False, status_key='completed',
            labels=dict(issue='有问题', manual='需人工核对', unfinished='未完成', clear='未见问题')))
        with self.assertRaises(SkillRunRouteError) as denied:
            self.get_detail(run_id)
        self.assertEqual(denied.exception.status_code, 409)

    def test_only_authorized_paginated_keys_enter_one_projection_query(self):
        old = self.insert_run(codes=('no_concern',))
        self.insert_run(codes=('issue',), owner=uuid4().hex)
        recent = self.insert_run(codes=('issue', None))
        with patch.object(saved_run_status, 'fetch_all', wraps=saved_run_status.fetch_all) as query:
            result = self.get_list(page_size=1)
            query.assert_called_once()
            self.assertEqual(query.call_args.args[2][-1], [recent])
            self.assertEqual(result['total'], 2)
        with patch.object(saved_run_status, 'fetch_all', wraps=saved_run_status.fetch_all) as query:
            self.assertEqual(self.get_list(page=2, page_size=1)['items'][0]['run_id'], old)
            query.assert_called_once()
            self.assertEqual(query.call_args.args[2][-1], [old])
        with patch.object(saved_run_status, 'fetch_all', wraps=saved_run_status.fetch_all) as query:
            self.assertEqual(self.get_list(page=3, page_size=1)['items'], [])
            query.assert_not_called()

    def test_batch_remains_candidate_and_non_checks_follow_execution(self):
        self.assert_facts(self.insert_run(codes=('issue',), batch=True), kind='check', state='unknown')
        self.assert_facts(self.insert_run(), kind='other', state='complete')
        self.assert_facts(self.insert_run(status='failed'), kind='other', state='incomplete',
                          summary='处理过程中出错，打开结果可查看详情')

    def test_saved_author_completion_agrees_in_detail_list_home_and_audit(self):
        from app.services.audit_service import list_general_task_audits

        def save_author(run_id, completion, organized=True):
            result = dict(schema='author_result/v1', shape=dict(kind='row',
                          fields=[dict(key='reason', label='理由', type='text')], sections=[]),
                          state='manual_required', organized=organized, reasons=['合成出处待核'])
            self.conn.execute("""UPDATE general_runs SET author_result_json=%s, completion_summary_json=%s WHERE run_id=%s""",
                (dumps_json(result), dumps_json(completion) if completion is not None else None, run_id))

        run = self.insert_run()
        uncounted = self.insert_run()
        unorganized = self.insert_run()
        missing = self.insert_run()
        parent = self.insert_run(batch=True)
        save_author(run, dict(state='coverage_unknown', label='待人工判断', manual_count=1))
        save_author(uncounted, dict(state='complete', manual_count=0))
        save_author(unorganized, dict(state='complete', manual_count=0), organized=False)
        save_author(missing, None)
        save_author(parent, dict(state='complete', manual_count=2))
        self.assert_facts(run, kind='other', state='complete', manual=True)
        self.assert_facts(uncounted, kind='other', state='complete', manual=True)
        self.assert_facts(unorganized, kind='other', state='complete')
        self.assert_facts(missing, kind='other', state='complete')
        self.assert_facts(parent, kind='other', state='unknown')
        facts = self.get_detail(run)['result_status_facts']
        home = self.get_list(only_mine=True, result_status='manual')
        audit = list_general_task_audits(self.conn, skill_id=self.skill_id, user_id=self.actor['user_id'],
                                         result_status='manual')
        for outlet in (home, audit):
            self.assertEqual(outlet['total'], 2)
            row = next(row for row in outlet['items'] if row['run_id'] == run)
            self.assertEqual(row['result_status_facts'], facts)

    def test_attention_filters_before_paging_and_keeps_the_same_owner_scope(self):
        from app.services.audit_service import list_general_task_audits

        manual = self.insert_run(codes=('manual_required',))
        unfinished = self.insert_run(status='failed')
        issue = self.insert_run(codes=('issue', None))
        another_owner = self.insert_run(codes=('manual_required',), owner=uuid4().hex)
        latest = None
        for _ in range(52):
            latest = self.insert_run()
        actor = {**self.actor, 'role': 'admin'}
        def list_page(**filters):
            return list_skill_runs(self.conn, skill_id=self.skill_id, include_filter_choices=False, **actor, **filters)
        self.assertEqual(list_page(only_mine=True, page_size=1)['items'][0]['run_id'], latest)
        for page, run_id, label in ((1, unfinished, 'unfinished'), (2, manual, 'manual')):
            result = list_page(only_mine=True, result_status='attention', page=page, page_size=1)
            self.assertEqual(result['total'], 2)
            self.assertEqual([row['run_id'] for row in result['items']], [run_id])
            self.assertEqual(result['items'][0]['result_status_facts']['status_key'], label)
            self.assertNotIn('conclusions', result)
        self.assertEqual(list_page(only_mine=True, result_status='attention', page=3, page_size=1)['items'], [])
        result = list_page(result_status='manual')
        self.assertEqual({row['run_id'] for row in result['items']}, {another_owner, manual})
        audit = list_general_task_audits(self.conn, skill_id=self.skill_id, user_id=self.actor['user_id'],
                                         result_status='issue', page_size=1)
        self.assertEqual(audit['total'], 1)
        self.assertEqual(audit['items'][0]['run_id'], issue)

    def test_attention_endpoint_returns_owned_pending_results_from_pg(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.api.deps import get_current_user, get_db
        from app.api.v1.skill_runs import router
        from app.schemas.auth import CurrentUser

        manual = self.insert_run(codes=('manual_required',))
        unfinished = self.insert_run(status='failed')
        self.insert_run(codes=('manual_required',), owner=uuid4().hex)
        self.insert_run(codes=('issue', None))
        for _ in range(6):
            self.insert_run()

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_db] = lambda: self.conn
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            **{**self.actor, 'role': 'admin'}, display_name='合成账号', auth_method='test')
        with TestClient(app) as client:
            response = client.get('/skill-runs', params=dict(result_status='attention', only_mine=True,
                include_legacy_outcome=False, include_filter_choices=False, page_size=5))
        self.assertEqual(response.status_code, 200)
        result = response.json()['data']
        self.assertEqual(result['total'], 2)
        self.assertEqual([(row['run_id'], row['result_status_facts']['status_key']) for row in result['items']],
            [(unfinished, 'unfinished'), (manual, 'manual')])

    def test_successful_partial_writing_uses_saved_completion_in_all_outlets(self):
        from app.services.audit_service import list_general_task_audits
        from app.services.general_run_persistence import execute_run_write
        from tests.unit.test_record_writing_window_recovery import synthetic_window_result

        engine, written = synthetic_window_result('capacity')
        self.assertEqual(written['status'], 'success')
        run_id = engine.run_ctx.run_id
        snapshot = {**engine.version, '_material_plan_snapshot': {'creation_intent': {'kind': 'writing'}}}
        execute_run_write(self.conn, """INSERT INTO general_runs(run_id, skill_id, user_id, input_text, status,
            created_at, inputs_json, output, output_object_json, trace_json, author_result_json,
            skill_version_snapshot_json, visibility_scope, run_purpose)
            VALUES (%s, %s, %s, '合成输入', %s, %s, '{}', %s, %s, %s, %s, %s, 'user', 'production_review')""",
            (run_id, self.skill_id, self.actor['user_id'], written['status'], self.now, written['output'],
             dumps_json(written['output_object']), dumps_json({'agent_trace': written['trace']}),
             dumps_json(written['author_result']), dumps_json(snapshot)))
        self.bind_record(run_id, self.actor['user_id'], **written['output_object']['encounter_ref'])
        saved = self.conn.execute('SELECT completion_state,completion_summary_json FROM general_runs WHERE run_id=%s',
                                  (run_id,)).fetchone()
        self.assertEqual(saved['completion_state'], 'incomplete')
        self.assertIs(loads_json(saved['completion_summary_json'], {})['record_writing']['partial_delivery'], True)

        self.assert_facts(run_id, kind='other', state='incomplete', summary='还有内容没处理完')
        expected = self.get_detail(run_id)['result_status_facts']
        home = self.get_list(only_mine=True, result_status='attention', include_filter_choices=False)
        audit = list_general_task_audits(self.conn, skill_id=self.skill_id, user_id=self.actor['user_id'],
                                         result_status='unfinished')
        for outlet in (home, audit):
            self.assertEqual(outlet['total'], 1)
            self.assertEqual([row['run_id'] for row in outlet['items']], [run_id])
            self.assertEqual(outlet['items'][0]['status'], 'success')
            self.assertEqual(outlet['items'][0]['result_status_facts'], expected)

    def test_result_filtered_pages_recheck_record_access_when_department_changes(self):
        from app.services.audit_service import list_general_task_audits

        owner = uuid4().hex
        self.conn.execute("""INSERT INTO users(user_id,username,password_hash,role,department,created_at,updated_at)
            VALUES (%s,%s,'synthetic','member','合成科室',%s,%s)""", (owner, owner, self.now, self.now))
        run_id = self.insert_run(status='failed', owner=owner)
        self.bind_record(run_id, owner)
        filter_page = saved_run_status.filter_run_result_page

        def revoke_after_selection(*args, **kwargs):
            total, selected = filter_page(*args, **kwargs)
            self.assertEqual((total, list(selected)), (1, [run_id]))
            self.assertIsNotNone(selected[run_id])
            self.conn.execute("UPDATE users SET department='另一科室' WHERE user_id=%s", (self.actor['user_id'],))
            return total, selected

        def audit(**filters):
            return list_general_task_audits(self.conn, skill_id=self.skill_id, user_id=self.actor['user_id'], **filters)

        for outlet in (self.get_list, audit):
            with self.subTest(outlet=outlet.__name__):
                self.conn.execute("UPDATE users SET department='合成科室' WHERE user_id=%s", (self.actor['user_id'],))
                with patch.object(saved_run_status, 'filter_run_result_page', side_effect=revoke_after_selection):
                    result = outlet(result_status='unfinished')
                self.assertEqual(result['total'], 1)
                self.assertEqual(result['items'], [])
        self.assertIsNone(audit(result_status='unfinished')['items'][0]['result_status_facts'])

    def test_saved_title_does_not_require_a_version_for_a_known_capability(self):
        run = self.insert_run()
        self.conn.execute('UPDATE general_runs SET skill_version_id=NULL WHERE run_id=%s', (run,))
        self.assertEqual(self.get_detail(run)['capability_name'], '合成能力')

    def test_scheduled_detail_supplies_the_bound_task_name(self):
        run, task = self.insert_run(), uuid4().hex
        self.conn.execute("""INSERT INTO scheduled_tasks(task_id, user_id, skill_id, task_name,
            config_updated_at, created_at, updated_at) VALUES (%s,%s,%s,'科室会议纪要',%s,%s,%s)""",
            (task, self.actor['user_id'], self.skill_id, self.now, self.now, self.now))
        self.conn.execute("""UPDATE general_runs SET run_purpose='scheduled_task', runtime_origin='internal',
            scheduled_task_id=%s WHERE run_id=%s""", (task, run))
        self.assertEqual(self.get_detail(run)['task_display_name'], '科室会议纪要')

    def test_home_selects_own_runs_before_pagination(self):
        own = self.insert_run()
        other = self.insert_run(owner=uuid4().hex)
        actor = {**self.actor, 'role': 'admin'}
        all_results = list_skill_runs(self.conn, skill_id=self.skill_id, page_size=1, **actor)
        own_results = list_skill_runs(self.conn, skill_id=self.skill_id, page_size=1, only_mine=True, **actor)
        self.assertEqual(all_results['items'][0]['run_id'], other)
        self.assertEqual(own_results['items'][0]['run_id'], own)
        self.assertEqual(own_results['total'], 1)

    def test_trial_and_formal_read_share_verified_result_facts(self):
        from app.api.v1.skill_test import _project_saved_version_preview

        run_id = self.insert_run(codes=('issue', None))
        self.conn.execute("""UPDATE general_runs SET run_purpose='studio_eval',runtime_origin='internal'
            WHERE run_id=%s""", (run_id,))
        preview = _project_saved_version_preview(self.conn, run_id, user_id=self.actor['user_id'], is_admin=False)
        detail = self.get_detail(run_id)
        self.assertEqual(preview['result_status_facts'], detail['result_status_facts'])
        self.assertTrue(preview['result_status_facts']['has_issues'])
        self.conn.execute("UPDATE general_runs SET output='tampered' WHERE run_id=%s", (run_id,))
        preview = _project_saved_version_preview(self.conn, run_id, user_id=self.actor['user_id'], is_admin=False)
        self.assertFalse(preview['result_status_facts']['has_issues'])
        self.assertFalse(preview['result_status_facts']['can_claim_clear'])

    def test_trial_preview_reports_recorded_model_usage_of_the_run_and_its_children(self):
        # Walkthrough 11-30 E5: the trial shows how much model quota it used, from the call audit only.
        from app.api.v1.skill_test import _project_saved_version_preview

        run_id, child = self.insert_run(), self.insert_run()
        self.conn.execute("""UPDATE general_runs SET run_purpose='studio_eval',runtime_origin='internal'
            WHERE run_id=%s""", (run_id,))
        self.conn.execute('UPDATE general_runs SET parent_run_id=%s WHERE run_id=%s', (run_id, child))
        preview = _project_saved_version_preview(self.conn, run_id, user_id=self.actor['user_id'], is_admin=False)
        self.assertIsNone(preview['model_usage'])
        other = self.insert_run()
        for source_id, audited, kind, task, prompt, completion in (
            (run_id, run_id, 'general_run', 'synthetic', 100, 10),
            (child, child, 'general_run', 'synthetic', 200, 20),
            (child, None, 'general_run', 'evidence_convergence', 400, 40),
            (run_id, run_id, 'unknown', 'generate_report', 300, 30),
            (run_id, None, 'unknown', 'generate_report', 900, 99),
            (child, other, 'general_run', 'synthetic', 900, 99),
            (run_id, run_id, 'unknown', 'synthetic', 900, 99),
            (run_id, run_id, 'sandbox', 'synthetic', 900, 99),
        ):
            self.conn.execute("""INSERT INTO llm_call_audit(audit_call_id, logical_call_id, source_kind, source_id, run_id,
                task_name, capability, provider_id, provider_name, api_base_fingerprint, model_id, model_alias,
                model_name, config_version, prompt_tokens, completion_tokens)
                VALUES (%s,%s,%s,%s,%s,%s,'chat','p','p','f','m','m','m',1,%s,%s)""",
                (uuid4().hex, uuid4().hex, kind, source_id, audited, task, prompt, completion))
        preview = _project_saved_version_preview(self.conn, run_id, user_id=self.actor['user_id'], is_admin=False)
        self.assertEqual(preview['model_usage'], {'calls': 4, 'tokens': 1100})

    def bind_record(self, run_id, owner, *, encounter_id=None, version_id=None):
        encounter_id, version_id = encounter_id or uuid4().hex, version_id or uuid4().hex
        document_id, file_id = uuid4().hex, uuid4().hex
        self.conn.execute('INSERT INTO encounters(encounter_id, uploaded_by, created_at) VALUES (%s, %s, %s)',
            (encounter_id, owner, self.now))
        self.conn.execute("""INSERT INTO files(file_id, original_name, file_sha256, file_size_bytes,
            created_at, storage_backend, source_channel)
            VALUES (%s, '合成材料', 'test', 1, %s, 'virtual', 'patient_record_upload')""", (file_id, self.now))
        self.conn.execute("INSERT INTO documents(document_id, owner_kind, created_at) VALUES (%s, 'encounter', %s)",
            (document_id, self.now))
        self.conn.execute("""INSERT INTO encounter_versions(version_id, encounter_id, document_id, file_id, file_sha256,
            uploaded_by, upload_sequence, idempotency_key, created_at) VALUES (%s, %s, %s, %s, 'test', %s, 1, %s, %s)""",
            (version_id, encounter_id, document_id, file_id, owner, version_id, self.now))
        self.conn.execute("""INSERT INTO encounter_run_bindings(run_id, encounter_id, version_id, context_json, created_at)
            VALUES (%s, %s, %s, '{}', %s)""", (run_id, encounter_id, version_id, self.now))
        return encounter_id, version_id

    def test_record_report_uses_verified_run_binding_and_published_issues(self):
        run_id = self.insert_run()
        encounter_id, version_id = self.bind_record(run_id, self.actor['user_id'])
        report = dict(encounter_ref=dict(encounter_id=encounter_id, version_id=version_id),
            record_evidence_status='verified', clinical_review_status='pending_pharmacist_review',
            facts=[dict(fact_id='f1', assertion='合成材料内容')],
            issues=[dict(problem='合成问题', fact_ids=['f1'], record_evidence_status='verified', basis_status='source_verified')],
            ledger=[dict(entry_id='e', verdict='not_checked', reason='合成缺口')])
        result = dict(output='合成正文', output_object=report,
            trace=dict(patient_record_report=dict(step='patient_record_result_contract', status='success',
                record_evidence_status='verified')))
        for expected, reference in ((True, version_id), (False, uuid4().hex)):
            report['encounter_ref']['version_id'] = reference
            seal_submission(result, run_id=run_id, version={'skill_version_id': self.text_version}, original_input='合成输入')
            self.conn.execute('UPDATE general_runs SET output = %s, output_object_json = %s, trace_json = %s WHERE run_id = %s',
                (result['output'], dumps_json(report), dumps_json({'agent_trace': result['trace']}), run_id))
            self.assert_facts(run_id, kind='check', state='incomplete' if expected else 'unknown', issues=expected,
                              summary='合成问题' if expected else None)
