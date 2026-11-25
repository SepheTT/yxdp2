"""Run badges use the same authorized and sealed facts on each formal read."""
from tests.support import test_env  # noqa: F401

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from app.core.config import get_settings
from app.core.database import dumps_json, get_conn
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
        if summary:
            expected['summary'] = summary
        row = next(row for row in self.get_list()['items'] if row['run_id'] == run_id)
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
            has_issues=False, needs_manual=False, can_claim_clear=False))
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
        self.assert_facts(run, kind='other', state='complete', manual=True, summary='1 项需要核对')
        self.assert_facts(uncounted, kind='other', state='complete', manual=True, summary='打开结果查看待核内容')
        self.assert_facts(unorganized, kind='other', state='complete')
        self.assert_facts(missing, kind='other', state='complete')
        self.assert_facts(parent, kind='other', state='unknown')
        facts = self.get_detail(run)['result_status_facts']
        home = self.get_list(only_mine=True)
        audit = list_general_task_audits(self.conn, skill_id=self.skill_id, user_id=self.actor['user_id'])
        for outlet in (home, audit):
            row = next(row for row in outlet['items'] if row['run_id'] == run)
            self.assertEqual(row['result_status_facts'], facts)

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

    def test_record_report_uses_verified_run_binding_and_published_issues(self):
        run_id = self.insert_run()
        encounter_id, version_id, document_id, file_id = (uuid4().hex for _ in range(4))
        self.conn.execute('INSERT INTO encounters(encounter_id, uploaded_by, created_at) VALUES (%s, %s, %s)',
            (encounter_id, self.actor['user_id'], self.now))
        self.conn.execute("""INSERT INTO files(file_id, original_name, file_sha256, file_size_bytes,
            created_at, storage_backend, source_channel)
            VALUES (%s, '合成材料', 'test', 1, %s, 'virtual', 'patient_record_upload')""", (file_id, self.now))
        self.conn.execute("INSERT INTO documents(document_id, owner_kind, created_at) VALUES (%s, 'encounter', %s)",
            (document_id, self.now))
        self.conn.execute("""INSERT INTO encounter_versions(version_id, encounter_id, document_id, file_id, file_sha256,
            uploaded_by, upload_sequence, idempotency_key, created_at) VALUES (%s, %s, %s, %s, 'test', %s, 1, %s, %s)""",
            (version_id, encounter_id, document_id, file_id, self.actor['user_id'], version_id, self.now))
        self.conn.execute("""INSERT INTO encounter_run_bindings(run_id, encounter_id, version_id, context_json, created_at)
            VALUES (%s, %s, %s, '{}', %s)""", (run_id, encounter_id, version_id, self.now))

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
