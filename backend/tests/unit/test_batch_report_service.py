"""Isolated PostgreSQL arbitration + stubbed model/sandbox; no external calls."""
from tests.support import test_env  # noqa: F401
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
import hashlib
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from docx import Document
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.database import execute, fetch_one, get_conn, utc_now_iso
from app.services import batch_report_service as reports
from app.services.run_artifact_service import resolve_accessible_artifact_path
from app.services.skill_result_view_service import ResultViewError
from tests.support.pg_temp_schema import set_up_temp_pg_schema, tear_down_temp_pg_schema

SHAPE = dict(kind='row', conclusion=dict(label='结论', options=['通过', '退回']), fields=[], sections=[])


def word_text(doc):
    return '\n'.join([p.text for p in doc.paragraphs] + [
        cell.text for table in doc.tables for row in table.rows for cell in row.cells
    ])


def docx_bytes():
    stream = BytesIO(); doc = Document(); doc.add_heading('汇总', 0); doc.add_paragraph('已自查'); doc.save(stream)
    return stream.getvalue()


class BatchReportPresentationTests(unittest.TestCase):
    def test_summary_word_and_excel_use_readable_sources_and_one_manual_reason(self):
        from collections import Counter
        from copy import deepcopy
        from openpyxl import load_workbook
        from app.services import check_items_batch_report as summary

        item = dict(
            reason='根据E0002（病案摘要），参照E0079和E0096，无法形成确定结论。另有规则E9999待核对。',
            recommendation='参照E0079、E0030、E0020、E0087–E0138和XE0002。',
            gap_reasons=['manual_required'],
            basis=[dict(role='background', wire_ref='E0002', quote='合成背景材料标题\n不得带出第二行原文'),
                   dict(role='local_rule_original', wire_ref='E0079', rule_origin='skill_check', quote='合成规则正文不得写入'),
                   dict(role='local_rule_original', wire_ref='E0079', rule_origin='skill_check', quote='合成第二条规则不得写入'),
                   dict(role='local_rule_original', wire_ref='E0030', quote='合成本院规则正文'),
                   dict(role='reference_original', wire_ref='E0020', document_name='合成资料', page_no=5)],
        )
        before = deepcopy(item)
        details = {status: [] for status in summary.DETAIL_CODES}
        details['manual_required'] = [summary._detail(item, 1, name, '检查方面', 'manual_required', display_packet_refs=True)
                                      for name in ('合成用药', '合成收费项', '合成检验')]
        projected = summary.Summary([('第 1 份', '需人工确认', '')], [], details, Counter(manual=1), 0, [])
        reason = '根据依据原文第1条 · 合成背景材料标题（病案摘要），参照技能规则原文（1、2）和（出处待核对），无法形成确定结论。另有技能规则（此条依据未核实）待核对。'
        advice = '参照技能规则原文（1、2）、本院规则原文、依据资料《合成资料》、（出处待核对）和XE0002。'
        location = '依据：技能规则、本院规则、合成资料 · 第 5 页。理由与原文见第 1 份单份结果。'
        doc = Document(BytesIO(summary.document(projected)))
        word = word_text(doc)
        self.assertEqual(word.count(reason), 3)
        self.assertEqual(word.count('建议：' + advice), 3)
        self.assertEqual(word.count(location), 3)
        book = load_workbook(BytesIO(summary.workbook(projected)), read_only=True)
        try:
            self.assertEqual([row[4:] for row in list(book['需人工核对'].values)[1:]], [(reason, advice, location)] * 3)
        finally:
            book.close()
        self.assertEqual(item, before)

    def test_missing_manual_reason_and_unlocated_source_have_plain_fallbacks(self):
        from app.services.check_items_batch_report import _detail

        item = dict(basis=[dict(role='object_original', wire_ref='E0001', quote='合成正文')],
                    gap_reasons=['manual_required'])
        self.assertEqual(_detail(item, 2, '合成对象', '方面', 'manual_required')[4:],
                         ('需要人工核对。', '', '理由与原文见第 2 份单份结果。'))
        item['review_reasons'] = ['没有规范资料。', '需要人工核对，原因见该项', '需确认记录日期。']
        self.assertEqual(_detail(item, 2, '合成对象', '方面', 'manual_required')[4], '没有规范资料。需确认记录日期。')
        item.update(reason='首条判断未收到冲突结果。', review_reasons=['收到冲突结果'])
        self.assertEqual(_detail(item, 2, '合成对象', '方面', 'manual_required')[4], '首条判断未收到冲突结果。收到冲突结果。')


class BatchReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        set_up_temp_pg_schema(cls, prefix='batch_report')

    @classmethod
    def tearDownClass(cls):
        tear_down_temp_pg_schema(cls)

    def setUp(self):
        self.owner, self.other, self.admin = ['user-' + uuid4().hex for _ in range(3)]
        self.parent, self.skill, self.child_version, self.wrapper = [str(uuid4()) for _ in range(4)]
        now = utc_now_iso()
        with get_conn() as conn:
            for uid, role in [(self.owner, 'member'), (self.other, 'member'), (self.admin, 'admin')]:
                execute(conn, """INSERT INTO users(user_id,username,password_hash,role,created_at,updated_at,is_active)
                    VALUES (%s,%s,'test',%s,%s,%s,TRUE)""", (uid, uid, role, now, now))
            execute(conn, """INSERT INTO skills(skill_id,skill_name,skill_code,skill_category,applicable_review_type,status,created_at,updated_at)
                VALUES (%s,'测试',%s,'general','general','published',%s,%s)""", (self.skill, self.skill, now, now))
            execute(conn, """INSERT INTO skill_versions(skill_version_id,skill_id,version_label,output_schema_json,created_at)
                VALUES (%s,%s,'1',%s,%s)""", (self.child_version, self.skill, json.dumps(dict(author_shape=SHAPE, batch_report={'requirement': '按结论统计'})), now))
            execute(conn, """INSERT INTO skill_versions(skill_version_id,skill_id,version_label,compiled_dsl_json,created_at)
                VALUES (%s,%s,'batch',%s,%s)""", (self.wrapper, self.skill, json.dumps(dict(frozen_dependencies=dict(skills=dict(
                    judge=dict(skill_version_id=self.child_version), check_record=dict(skill_version_id=self.child_version))))), now))
            execute(conn, """INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,input_text,status,created_at,ended_at,inputs_json,output_object_json)
                VALUES (%s,%s,%s,%s,'','success',%s,%s,%s,%s)""", (self.parent, self.skill, self.wrapper, self.owner,
                    now, now, json.dumps({'_table_review': {'kind': 'user_table_review/v1', 'inputs': {'file': 'fixture'}, 'item_count': 0}}), json.dumps({'batch_status':'all_succeeded'})))
            conn.commit()
        from app.core.config import get_settings
        path = get_settings().storage_root / ('report-source-' + self.parent + '.xlsx')
        path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(b'synthetic source')
        self.enterContext(patch('app.services.table_review_entry_service.file_path', return_value=path))
        self.enterContext(patch('app.services.table_review_service.frozen_file_hashes', return_value=[{hashlib.sha256(path.read_bytes()).hexdigest()}]))
        self.original_enqueue = reports.enqueue_report
        self.enqueue = self.enterContext(patch.object(reports, 'enqueue_report', new_callable=AsyncMock))

    def request(self, role='member', user=None, trigger='manual'):
        with get_conn() as conn:
            return reports.request_report(conn, self.parent, user_id=user or self.owner, role=role, trigger=trigger)

    def get(self, *, admin=False):
        with get_conn() as conn:
            return reports.get_report(conn, self.parent, user_id=self.admin if admin else self.owner,
                                      role='admin' if admin else 'member')

    def update(self, sql, params=()):
        with get_conn() as conn:
            execute(conn, sql, params); conn.commit()

    def test_post_deduplicates_pending_and_running(self):
        self.assertEqual(self.request()['status'], 'pending')
        self.request(); self.assertEqual(self.enqueue.await_count, 1)
        self.update("UPDATE batch_reports SET status='running' WHERE parent_run_id=%s", (self.parent,))
        self.assertEqual(self.request()['status'], 'running'); self.assertEqual(self.enqueue.await_count, 1)

    def test_simultaneous_post_has_one_upsert_winner(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        barrier = Barrier(2)
        def request():
            barrier.wait()
            return self.request()
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda _: request(), range(2)))
        self.assertEqual([r['status'] for r in responses], ['pending', 'pending'])
        self.assertEqual(self.enqueue.await_count, 1)

    def test_arq_uses_fixed_id_and_worker_does_not_retain_results(self):
        import asyncio
        pool = AsyncMock()
        with patch('arq.create_pool', new_callable=AsyncMock, return_value=pool):
            asyncio.run(self.original_enqueue(self.parent))
        pool.enqueue_job.assert_awaited_once_with('run_batch_report_job', self.parent, _job_id='batch-report:' + self.parent)
        pool.aclose.assert_awaited_once()
        from app import worker
        function = next(f for f in worker.WorkerSettings.functions if getattr(f, 'name', None) == 'run_batch_report_job')
        self.assertEqual(function.keep_result_s, 0)
        self.assertEqual(function.timeout_s, 960)

    def test_terminal_once_and_continued_batch_enqueues_again(self):
        reports.ensure_batch_report(self.parent); reports.ensure_batch_report(self.parent)
        self.assertEqual(self.enqueue.await_count, 1)
        self.update("UPDATE batch_reports SET status='done' WHERE parent_run_id=%s", (self.parent,))
        reports.ensure_batch_report(self.parent)
        self.assertEqual(self.enqueue.await_count, 1)
        later = (datetime.now(timezone.utc) + timedelta(seconds=1)).isoformat()
        self.update("UPDATE general_runs SET ended_at=%s WHERE run_id=%s", (later, self.parent))
        reports.ensure_batch_report(self.parent)
        self.assertEqual(self.enqueue.await_count, 2)

    def test_get_turns_older_pending_or_running_into_interrupted_and_manual_can_retry(self):
        self.update("UPDATE general_runs SET ended_at=%s WHERE run_id=%s",
                    ((datetime.now(timezone.utc)-timedelta(hours=1)).isoformat(), self.parent))
        for state in ('pending', 'running'):
            self.request()
            self.update("UPDATE batch_reports SET status=%s,started_at=%s WHERE parent_run_id=%s",
                        (state, (datetime.now(timezone.utc)-timedelta(minutes=31)).isoformat(), self.parent))
            result = self.get()
            self.assertEqual((result['status'], result['reason']), ('failed', '生成中断'))
        self.assertEqual(self.request()['status'], 'pending')
        self.assertEqual(self.enqueue.await_count, 3)

    def test_non_batch_running_and_other_users_cannot_generate(self):
        with self.assertRaises(ResultViewError) as caught:
            self.request(user=self.other)
        self.assertEqual(caught.exception.status, 403)
        with self.assertRaises(ResultViewError):
            self.request(role='viewer')
        with self.assertRaises(ResultViewError):
            self.request(role='admin', user=self.admin)
        self.update("UPDATE general_runs SET status='running' WHERE run_id=%s", (self.parent,))
        with self.assertRaisesRegex(ResultViewError, 'batch_report_batch_running'):
            self.request()
        self.update("UPDATE general_runs SET inputs_json='{}' WHERE run_id=%s", (self.parent,))
        with self.assertRaisesRegex(ResultViewError, 'batch_report_not_batch'):
            self.request()

    def test_failed_parent_with_partial_results_is_eligible(self):
        self.update("UPDATE general_runs SET status='failed',output_object_json=%s WHERE run_id=%s",
                    (json.dumps({'batch_status': 'completed_with_failures'}), self.parent))
        self.assertEqual(self.request()['status'], 'pending')

    def test_cancelled_parent_does_not_freeze_a_still_running_child(self):
        profile = self.set_check_items_version()
        obj, report = self.table_check_report()
        child = self.insert_check_items(profile, 0, obj=obj, report=report)
        self.update("UPDATE general_runs SET status='running' WHERE run_id=%s", (child,))
        self.update("UPDATE general_runs SET status='cancelled' WHERE run_id=%s", (self.parent,))
        with patch('app.services.general_task_service._call_llm_with_tools') as model:
            self.request()
            reports.run_report(self.parent)
            result = self.get()
            self.assertEqual(result['failure_code'], 'batch_report_children_running')
            self.assertIsNone(result['docx_path'])
            model.assert_not_called()
        self.update("UPDATE general_runs SET status='cancelled' WHERE run_id=%s", (child,))
        self.finish_check_items()

    def test_report_uses_frozen_batch_date(self):
        profile = self.set_check_items_version()
        obj, report = self.table_check_report()
        self.insert_check_items(profile, 0, obj=obj, report=report)
        self.update("UPDATE general_runs SET ended_at=%s WHERE run_id=%s",
                    ('2026-11-05T20:14:00+00:00', self.parent))
        from app.services.report_blueprint_word import render_word
        with patch('app.services.report_blueprint_word.render_word', wraps=render_word) as render:
            self.finish_check_items()
        self.assertEqual(render.call_args.kwargs['generated_date'], '2026-11-05')

    def test_unreadable_report_input_stops_before_model(self):
        for status in ('manual', 'auto'):
            with self.subTest(trigger=status):
                self.set_check_items_version(count=4, analysis=True)
                with patch('app.services.general_task_service._call_llm_with_tools') as model:
                    self.request(trigger=status)
                    reports.run_report(self.parent)
                    model.assert_not_called()
                self.assertEqual(self.get()['failure_code'], 'batch_report_ledger_invalid')
                self.assertIsNone(self.get()['xlsx_path'])

    def test_report_input_failure_is_specific_and_preserves_parent_result(self):
        self.set_check_items_version()
        self.request()
        reports.run_report(self.parent)
        result = self.get()
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['failure_code'], 'batch_report_ledger_invalid')
        self.assertIsNone(result['docx_path'])
        self.assertTrue(result['can_generate'])
        with get_conn() as conn:
            parent = fetch_one(conn, 'SELECT status,output_object_json FROM general_runs WHERE run_id=%s', (self.parent,))
        self.assertEqual(parent['status'], 'success')
        self.assertEqual(json.loads(parent['output_object_json']), {'batch_status': 'all_succeeded'})

    def test_version_without_author_shape_uses_default_blueprint(self):
        self.update("UPDATE skill_versions SET output_schema_json='{}' WHERE skill_version_id=%s", (self.child_version,))
        self.assertEqual(self.get()['failure_code'], 'not_requested')
        self.enqueue.assert_not_awaited()
        doc, _ = self.read_check_items_artifacts(self.finish_check_items())
        self.assertIn('批量概况', word_text(doc))

    def set_check_items_version(self, *, records=False, count=1, requirement=None, kind=None, analysis=False):
        profile, marker, domain = (
            ('encounter_batch_v1', '_batch_check', 'patient_record_report') if records
            else ('user_table_review/v1', '_table_review', 'table_review_report')
        )
        contract = dict(schema_version='check_items/v1', kind=kind or domain,
                        checks=[dict(check_id='c1', label='检查1'), dict(check_id='c2', label='检查2'),
                                dict(check_id='c3', label='检查3')])
        schema = dict(result_contract=contract)
        if analysis:
            from app.schemas.report_blueprint import default_blueprint, Prose
            blueprint = default_blueprint()
            blueprint.batch.parts.append(Prose(kind='prose', id='analysis', title='分析', requirement='汇总已核对的结果'))
            schema['report_blueprint'] = blueprint.model_dump(mode='json')

        if requirement is not None:
            schema['batch_report'] = {'requirement': requirement}
        inputs = dict(encounters=[self.record_refs(i) for i in range(count)]) if records else dict(file='fixture')
        self.update('UPDATE skill_versions SET output_schema_json=%s WHERE skill_version_id=%s',
                    (json.dumps(schema), self.child_version))
        self.update('UPDATE general_runs SET inputs_json=%s WHERE run_id=%s',
                    (json.dumps({marker: dict(kind=profile, inputs=inputs, item_count=count)}), self.parent))
        if records:
            self.enterContext(patch('app.services.batch_check_service.batch_read_access', return_value=(True, None)))
            self.enterContext(patch('app.services.batch_check_service.batch_parent_access', return_value=(True, None)))
        return profile

    def insert_check_items(self, profile, index, *, report=None, obj=None, unadopted=False, trace_floor=None,
                           composition_gaps=None, output='完成'):
        from app.services.common_result_exit_service import seal_submission
        is_table = profile == 'user_table_review/v1'
        child_id = f'{self.parent}-{index}' if report else None
        now = utc_now_iso()
        if report:
            original = {'input': '合成资料'}
            floor = report['evidence_floor'] if trace_floor is None else trace_floor
            signed = seal_submission(dict(output=output, output_object=report, trace=dict(evidence_floor=floor)),
                                     run_id=child_id, version={'skill_version_id': self.child_version}, original_input=original)
            options = {'_table_object_binding': dict(item_key=obj['item_key'], parent_run_id=self.parent)} if is_table else {}
            self.update("""INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,parent_run_id,input_text,status,
                created_at,ended_at,output,output_object_json,inputs_json,options_json,trace_json)
                VALUES (%s,%s,%s,%s,%s,'','success',%s,%s,%s,%s,%s,%s,%s)""",
                (child_id, self.skill, self.child_version, self.owner, self.parent, now, now, signed['output'],
                 json.dumps(report), json.dumps(original), json.dumps(options), json.dumps(signed['trace'])))
        result = (dict(child_run=dict(run_id=child_id), **(
            {} if unadopted else dict(result=dict(check_items_report=report, child_run_id=child_id,
                   verdict=report['overall_verdict'], findings=[],
                   composition_gaps=(composition_gaps if composition_gaps is not None else
                                     ['input_gap'] if obj.get('gaps') else []))))) if is_table and report else {})
        record = {} if is_table else self.record_refs(index)
        self.update("""INSERT INTO workflow_v2_iteration_items(parent_run_id,iteration_node_id,item_index,profile,
            encounter_id,version_id,child_run_id,item_key,frozen_input_json,status,attempt,attempts_json,result_json,created_at,updated_at)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,1,'[]',%s,%s,%s)""", (
                self.parent, 'review', index, profile, record.get('encounter_id'), record.get('version_id'),
                None if is_table else child_id, (obj or {}).get('item_key'), json.dumps(obj or {}),
                'success' if report and not unadopted else 'failed', json.dumps(result), now, now))
        return child_id

    def test_both_batch_profiles_ignore_legacy_text_and_contract_kind_for_eligibility(self):
        for records in (False, True):
            for requirement, kind in (('', None), ('旧汇总要求', 'other')):
                with self.subTest(records=records, requirement=requirement):
                    self.set_check_items_version(records=records, kind=kind, requirement=requirement)
                    self.assertEqual(self.get()['failure_code'], 'not_requested')
        self.enqueue.assert_not_awaited()

    def test_author_blueprint_keeps_check_items_ledger_and_ignores_legacy_text(self):
        from app.schemas.report_blueprint import default_blueprint, FixedText
        profile = self.set_check_items_version(requirement='旧汇总文字')
        blueprint = default_blueprint()
        blueprint.batch.parts.insert(0, FixedText(kind='text', id='preface', title='前言', text='冻结新大纲'))
        self.update("""UPDATE skill_versions SET output_schema_json=(output_schema_json::jsonb || %s::jsonb)::text
                        WHERE skill_version_id=%s""",
                    (json.dumps({'report_blueprint': blueprint.model_dump(mode='json'), 'author_shape': SHAPE}), self.child_version))
        obj, report = self.table_check_report()
        self.insert_check_items(profile, 0, obj=obj, report=report)
        doc, book = self.read_check_items_artifacts(self.finish_check_items())
        self.assertIn('冻结新大纲', word_text(doc))
        self.assertNotIn('旧汇总文字', word_text(doc))
        self.assertIn('发现的问题', book.sheetnames)

    def test_check_items_rejects_incomplete_ledger(self):
        self.set_check_items_version()
        self.assertEqual(self.request()['status'], 'pending')
        reports.run_report(self.parent)
        self.assertEqual(self.get()['failure_code'], 'batch_report_ledger_invalid')

    def test_check_items_new_terminal_replaces_inflight_request(self):
        self.set_check_items_version()
        self.assertEqual(self.request(trigger='auto')['status'], 'pending')
        first_id = self.enqueue.await_args.args[1]
        self.update("UPDATE batch_reports SET status='running' WHERE parent_run_id=%s", (self.parent,))
        self.assertEqual(self.request(trigger='auto')['status'], 'running')
        self.assertEqual(self.enqueue.await_count, 1)
        self.update('UPDATE general_runs SET ended_at=%s WHERE run_id=%s', (utc_now_iso(), self.parent))
        self.assertEqual(self.request(trigger='auto')['status'], 'pending')
        second_id = self.enqueue.await_args.args[1]
        self.assertNotEqual(first_id, second_id)
        reports.run_report(self.parent, first_id)
        self.assertEqual(self.get()['status'], 'pending')

    def record_refs(self, index):
        return dict(encounter_id=f'{self.parent}-e{index}', version_id=f'{self.parent}-v{index}')

    def make_record_binding(self, index, child_id):
        now = utc_now_iso()
        record = self.record_refs(index)
        encounter, version = record['encounter_id'], record['version_id']
        file_id, document = f'{child_id}-file', f'{child_id}-doc'
        with get_conn() as conn:
            execute(conn, 'INSERT INTO encounters(encounter_id,uploaded_by,created_at) VALUES(%s,%s,%s)',
                    (encounter, self.owner, now))
            execute(conn, """INSERT INTO files(file_id,original_name,file_sha256,file_size_bytes,created_at,storage_backend)
                VALUES(%s,'test','test',1,%s,'virtual')""", (file_id, now))
            execute(conn, """INSERT INTO documents(document_id,owner_kind,created_at)
                VALUES(%s,'encounter',%s)""", (document, now))
            execute(conn, """INSERT INTO encounter_versions(version_id,encounter_id,document_id,file_id,file_sha256,
                uploaded_by,upload_sequence,idempotency_key,created_at) VALUES(%s,%s,%s,%s,'test',%s,1,%s,%s)""",
                    (version, encounter, document, file_id, self.owner, version, now))
            execute(conn, """INSERT INTO encounter_run_bindings(run_id,encounter_id,version_id,context_json,created_at)
                VALUES(%s,%s,%s,'{}',%s)""", (child_id, encounter, version, now))
            conn.commit()

    def table_check_report(self, label='样例收费', *, index=0, gap=False, codes=('issue', 'manual_required', 'not_applicable'),
                           check_count=3, run_id=None, version_id=None, reason_excerpt=''):
        from app.services.check_items_contract import LABELS, build_check_items_report, freeze, table_declaration
        from app.services.evidence_floor_service import qualify_item

        ref = dict(item_key=label, file_id='file', file_hash='hash', sheet='原表', row_indices=[7], source_type='spreadsheet')
        obj = dict(ref, group_key=label, cell_refs={'a': dict(file_id='file', file_hash='hash', sheet='原表')},
                   gaps=[{'reason': 'group_key_missing'}] if gap else [])
        contract = table_declaration([dict(check_id=f'c{i}', label=f'检查{i}', instruction='核对已知结果')
                                      for i in range(1, check_count + 1)], description='合成用例')
        snapshot = freeze(contract, {label: {'name': label}}, complete=True, generation={},
                          context={'general_run_id': run_id or f'{self.parent}-{index}', 'table_ref': ref},
                          version_id=version_id or self.child_version)
        items, findings = {}, {}
        for check, code in zip(contract['checks'], codes):
            if code is None:
                continue
            key = (label, check['check_id'])
            basis = [dict(role='object_original', document_name='原表', row_no=7, quote=reason_excerpt or '禁止输出的合成摘录')]
            if code == 'issue':
                basis.append(dict(role='reference_original', document_name='样例规则', page_no=5, quote='另一段合成摘录'))
            draft = dict(object_id=key[0], check_id=key[1], conclusion_code=code, conclusion=LABELS[code],
                         reason=f'【{LABELS[code]}】已核对合成材料{reason_excerpt}', recommendation='请核对对应记录')
            items[key], findings[key] = qualify_item(draft, check, basis, object_collection='table_objects')
        report, _ = build_check_items_report(snapshot, items, findings)
        return obj, report

    def record_check_report(self, index, label='样例用药', *, excluded=False, empty=False, clear=False):
        from tests.unit.test_packet_v2 import EvidenceTests
        from tests.support.packet_v2 import answer, frozen, row, snapshot, version
        from app.services import packet_fact_preparation as facts, packet_layered_evidence as layered
        from app.services.check_items_contract import build_check_items_report, digest

        fixture = EvidenceTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        saved, items, findings = fixture.s, fixture.acc.item_rows, fixture.acc.item_findings
        if empty:
            saved = snapshot([])
        elif clear:
            record = row(1)
            saved = snapshot([record])
            fixture.submit(answer(basis=[dict(ref='E0001', role='object_original', quote='合成原行1')]))
            policy = saved['packet_v2']['fact_preparation']
            peers = facts.prepare_sets([record], policy, complete=True)['peers']
            proof = facts.event_shape(peers, dict(object_id='o1', members=[record]), policy['scope_annotation'], policy['value_sets'])
            for cid in ('c2', 'c3'):
                items['o1', cid], findings['o1', cid] = layered.host_item(saved, ('o1', cid), proof)
        elif excluded:
            declared = version()
            record = row(1)
            declared['skill_config']['material_plan']['fact_preparation']['scope_annotation'][
                'excluded_check_ids_by_shape']['verified_single_member'] = ['c1', 'c2', 'c3']
            saved = snapshot([record], declared)
            policy = saved['packet_v2']['fact_preparation']
            peers = facts.prepare_sets([record], policy, complete=True)['peers']
            proof = facts.event_shape(peers, dict(object_id='o1', members=[record]), policy['scope_annotation'], policy['value_sets'])
            for cid in saved['check_ids']:
                items['o1', cid], findings['o1', cid] = layered.host_item(saved, ('o1', cid), proof)
        else:
            fixture.submit(answer(label='有问题', reason='保存的检查理由见E0001。', basis=[
                dict(ref='E0001', role='object_original', quote='合成原行1')]))
            fixture.submit(answer(cid='c2', label='有问题', reason='拒绝后不得进入汇总的理由', basis=[
                dict(ref='E9999', role='object_original', quote='拒绝的引用')]))
            policy = frozen()['fact_preparation']
            record = row(1)
            peers = facts.prepare_sets([record], policy, complete=True)['peers']
            proof = facts.event_shape(peers, dict(object_id='o1', members=[record]), policy['scope_annotation'], policy['value_sets'])
            items['o1', 'c3'], findings['o1', 'c3'] = layered.host_item(saved, ('o1', 'c3'), proof)
        if saved['objects']:
            saved['objects'][0]['name'] = label
        saved.update(run_id=f'{self.parent}-{index}', skill_version_id=self.child_version)
        saved['encounter_ref'] = self.record_refs(index)
        saved['snapshot_hash'] = digest({k: v for k, v in saved.items() if k != 'snapshot_hash'})
        report, _ = build_check_items_report(saved, items, findings)
        return report

    def test_batch_status_requires_every_frozen_child_to_be_readable_before_marking_clear(self):
        from app.services.skill_result_view_service import batch_status, batch_view

        profile = self.set_check_items_version(records=True, count=2)
        for index in range(2):
            child = self.insert_check_items(profile, index, report=self.record_check_report(index, clear=True))
            self.make_record_binding(index, child)
            self.update("UPDATE files SET source_channel='patient_record_upload' WHERE file_id=%s", (child + '-file',))
        args = dict(user_id=self.owner, role='member')
        with get_conn() as conn:
            self.assertTrue(batch_status(conn, self.parent, **args)['can_claim_clear'])
            self.assertEqual(batch_view(conn, self.parent, **args)['display_counts']['clear'], 2)
        self.update('UPDATE encounters SET uploaded_by=%s WHERE encounter_id=%s',
                    (self.other, self.record_refs(1)['encounter_id']))
        self.update('UPDATE encounter_versions SET uploaded_by=%s WHERE version_id=%s',
                    (self.other, self.record_refs(1)['version_id']))
        with get_conn() as conn:
            facts = batch_status(conn, self.parent, **args)
            self.assertFalse(facts['can_claim_clear'])
            self.assertFalse(facts['has_issues'])
            self.assertEqual(facts['state'], 'unknown')
            self.assertEqual(batch_view(conn, self.parent, **args)['display_counts']['clear'], 1)

    def test_batch_status_uses_saved_children_only_on_detail_and_never_uses_record_access_copy_as_summary(self):
        from app.services.saved_run_status import read_authorized_run_detail_status
        from app.services.skill_result_view_service import batch_view
        from app.services.audit_service import list_general_task_audits
        from app.services.skill_run_router_service import list_skill_runs

        profile = self.set_check_items_version(records=True)
        child = self.insert_check_items(profile, 0, report=self.record_check_report(0, 'a' * 40))
        self.make_record_binding(0, child)
        self.update("UPDATE files SET source_channel='patient_record_upload' WHERE file_id=%s", (child + '-file',))
        self.update("UPDATE general_runs SET run_purpose='production_review' WHERE run_id=%s", (self.parent,))
        with get_conn() as conn:
            assert_inputs = json.loads(fetch_one(conn, 'SELECT inputs_json FROM general_runs WHERE run_id=%s',
                (self.parent,))['inputs_json'])
            detail = read_authorized_run_detail_status(conn, self.parent, user_id=self.owner, role='member',
                                                        inputs=assert_inputs)
            self.assertTrue(detail['has_issues'])
            self.assertNotIn('病历不可查看', detail.get('summary', ''))
            view = batch_view(conn, self.parent, user_id=self.owner, role='member')
            self.assertEqual(view['display_counts']['problem'], 1)
            with patch('app.services.skill_result_view_service.batch_rows', side_effect=AssertionError('batch rows opened')):
                listed = list_skill_runs(conn, skill_id=self.skill, page_size=20, include_legacy_outcome=False,
                    user_id=self.owner, role='member', department=None, is_department_head=False)
                audited = list_general_task_audits(conn, skill_id=self.skill, page_size=50, user_id=self.admin)
            for page in (listed, audited):
                [run] = page['items']
                self.assertEqual(run['run_id'], self.parent)
                self.assertEqual(run['result_status_facts']['state'], 'unknown')
                self.assertFalse(run['result_status_facts']['has_issues'])
                self.assertNotIn('summary', run['result_status_facts'])

    def test_batch_status_recognizes_old_writing_from_the_saved_view(self):
        from app.services.author_result_service import project_record_writing
        from app.services.skill_result_view_service import batch_status, batch_view
        from tests.unit.test_record_writing_presentation import saved_report

        profile = self.set_check_items_version(records=True)
        version, report = saved_report()
        self.update("UPDATE skill_versions SET output_schema_json='{}' WHERE skill_version_id=%s", (self.child_version,))
        child = self.insert_check_items(profile, 0, report=report, trace_floor={})
        self.make_record_binding(0, child)
        self.update("UPDATE files SET source_channel='patient_record_upload' WHERE file_id=%s", (child + '-file',))
        self.update("UPDATE general_runs SET author_result_json=%s WHERE run_id=%s",
                    (json.dumps(project_record_writing(version, report)), child))
        with get_conn() as conn:
            args = dict(user_id=self.owner, role='member')
            view = batch_view(conn, self.parent, **args)
            facts = batch_status(conn, self.parent, **args)
            self.assertEqual(view['result_kind'], 'writing')
            self.assertEqual(facts['kind'], 'other')
            self.assertEqual(facts['state'], 'complete' if view['display_counts']['completed'] else 'incomplete')
        doc, _ = self.read_check_items_artifacts(self.finish_check_items())
        self.assertIn('完成 ', word_text(doc))
        self.assertNotIn('未发现问题', word_text(doc))

    def test_default_batch_report_delivers_saved_writing_in_word_and_preview(self):
        from types import SimpleNamespace
        from app.schemas.report_blueprint import default_blueprint
        from app.services.author_result_service import project_record_writing
        from app.services.report_blueprint_workspace import batch_preview
        from app.services.skill_result_view_service import batch_view
        from tests.unit.test_record_writing_presentation import saved_report

        profile = self.set_check_items_version(records=True, count=2)
        version, report = saved_report()
        self.update("UPDATE skill_versions SET output_schema_json='{}' WHERE skill_version_id=%s", (self.child_version,))
        children = [self.insert_check_items(profile, i, report=report, trace_floor={}) for i in range(2)]
        for i, child in enumerate(children):
            self.make_record_binding(i, child)
            self.update("UPDATE files SET source_channel='patient_record_upload' WHERE file_id=%s", (child + '-file',))
            self.update("UPDATE general_runs SET skill_version_snapshot_json=%s WHERE run_id=%s",
                        (json.dumps(version), child))
        author = project_record_writing(version, report)
        self.update('UPDATE general_runs SET author_result_json=%s WHERE run_id=%s', (json.dumps(author), children[0]))
        report['record_writing'].update(prose='', prose_hash='', segments=[], sections=[], completed=False, status='partial')
        ungenerated = project_record_writing(version, report)
        self.assertEqual(list(ungenerated['sections'].values()), ['本节未生成'] * 3)
        self.update("""UPDATE general_runs SET author_result_json=%s, status='failed',
                        error_text='writing_full_source_too_large' WHERE run_id=%s""",
                    (json.dumps(ungenerated), children[1]))
        result = self.finish_check_items()
        doc, book = self.read_check_items_artifacts(result)
        actor = SimpleNamespace(user_id=self.owner, role='member', is_admin=False)
        outline = default_blueprint()
        with get_conn() as conn, \
                patch('app.services.authoring_workspace_service._owned', return_value=({}, {}, None)), \
                patch('app.services.authoring_workspace_service._attempt_for_run'), \
                patch('app.services.authoring_workspace_service._preview'), \
                patch('app.services.report_blueprint_workspace.draft_value', return_value=outline):
            preview = batch_preview(conn, 'draft', self.parent, actor)['view']
            page = batch_view(conn, self.parent, user_id=self.owner, role='member')
            rows = page['rows']
        overview, first, second = preview['blocks']
        self.assertEqual(first['title'], f"第 1 份 · {rows[0]['label']}")
        self.assertEqual(second['title'], f"第 2 份 · {rows[1]['label']}")
        sections = rows[0]['view']['sections']
        self.assertEqual([section['title'] for section in sections], ['活动背景', '票务安排', '场地交接'])
        self.assertIn('用药日期2025-07-26，持续16天。', first['text'])
        self.assertIn('病历原文 · 第1页', first['text'])
        self.assertIn('（待核）', first['text'])
        self.assertIn('• 疗效监测', first['text'])
        self.assertNotRegex(first['text'], r'R\d+|\*\*|待核：')
        self.assertEqual(overview['text'], '共 2 份，完成 1 份，失败 1 份。')
        self.assertEqual(result['delivery_scope']['check'], overview['text'])
        self.assertEqual([(row['display_bucket'], row['display']) for row in rows], [('completed', '完成'), ('failed', '失败')])
        self.assertEqual([page['display_counts'][key] for key in ('completed', 'failed', 'not_finished')], [1, 1, 0])
        self.assertEqual(second['text'], '')
        self.assertEqual(second['note'], '失败。 这份资料太长，当前写作方式一次读不完。请缩小资料范围后重试。 未生成正文。')
        self.assertEqual([p.text for p in doc.paragraphs], ['批量汇总报告'] + [
            block[key] for block in preview['blocks'] for key in ('title', 'text', 'note') if block.get(key)])
        self.assertEqual(len(doc.tables), 0)
        self.assertNotRegex(word_text(doc), r'发现的问题|未完成的检查项|按检查项汇总|逐份结论与限制|共\s*\d+\s*节、\s*\d+\s*字')
        try:
            self.assertEqual(book.sheetnames, ['本次检查', '明细', '逐份结论与限制'])
            self.assertEqual(book['本次检查']['A1'].value, overview['text'])
            self.assertEqual([row[1] for row in list(book['明细'].values)[1:]], ['完成', '失败'])
            self.assertNotRegex(str(list(book['逐份结论与限制'].values)), r'共\s*\d+\s*节、\s*\d+\s*字')
        finally:
            book.close()

    def test_default_batch_report_with_ledger_matches_main_word_and_workbook(self):
        from app.schemas.author_shape import _digest

        profile = self.set_check_items_version()
        obj, report = self.table_check_report('合成对象甲', codes=('issue', 'manual_required', None))
        self.insert_check_items(profile, 0, obj=obj, report=report)
        doc, book = self.read_check_items_artifacts(self.finish_check_items())
        try:
            # Exact main 70318c556, with data in each of the three check detail sections.
            new = '共 1 份资料。有问题 1 份，需人工核对 1 份，未完成 1 份。同一份资料可能涉及多项情况。'
            old = ('共 1 份资料。有问题 1 份，需人工核对 1 份，未完成 1 份，未见问题 0 份'
                   '（另计无适用对象 0 份、范围外 0 份）。同一份资料可能涉及多项情况。')
            self.assertEqual(doc.element.xml.count(new), 1)
            self.assertEqual(book['本次检查']['A1'].value.count(new), 1)
            self.assertEqual(hashlib.sha256(doc.element.xml.replace(new, old).encode()).hexdigest(),
                             '5f6bf550febfd46a8678da9a31229f09ca0d1c97c31db0f5ec68b6d96e429700')
            cells = [(sheet.title, [tuple(value.replace(new, old) if isinstance(value, str) else value for value in row)
                                    for row in sheet.values]) for sheet in book]
            self.assertEqual(_digest(cells),
                             '69c8a440861fb1d47e4dd625dd0d7205f9df05027068b92efd7f6a4302858a79')
        finally:
            book.close()

    def test_default_batch_report_explains_empty_check_sections(self):
        profile = self.set_check_items_version()
        obj, report = self.table_check_report(codes=('no_concern',) * 3)
        self.insert_check_items(profile, 0, obj=obj, report=report)
        doc, book = self.read_check_items_artifacts(self.finish_check_items())
        book.close()
        self.assertEqual(len(doc.tables), 2)
        self.assertTrue(all(len(table.rows) > 1 for table in doc.tables))
        self.assertIn('本批暂无已记录的问题。', word_text(doc))
        self.assertIn('本批没有标记为“需人工核对”的检查项。', word_text(doc))
        self.assertIn('本批没有已记录的未完成检查项。', word_text(doc))

    def finish_check_items(self):
        with patch('app.services.general_task_service._call_llm_with_tools') as model:
            self.request()
            reports.run_report(self.parent, self.enqueue.await_args.args[1])
            model.assert_not_called()
        report = self.get()
        self.assertEqual(report['status'], 'done', report)
        self.assertIsNone(report['model_name'])
        return report

    def read_check_items_artifacts(self, report):
        from openpyxl import load_workbook
        with get_conn() as conn:
            paths = [resolve_accessible_artifact_path(conn, run_id=self.parent, artifact_path=report[f'{kind}_path'],
                     user_id=self.owner, role='member') for kind in ('docx', 'xlsx')]
        return Document(paths[0]), load_workbook(paths[1])

    def test_check_items_table_adoption_completion_and_confirm(self):
        profile = self.set_check_items_version(count=5, requirement='')
        specs = [('样例收费', True, ('issue', 'manual_required', None)),
                 ('组合资料不全', True, ('no_concern', 'no_concern', 'no_concern')),
                 ('未采纳对象', False, ('issue', 'issue', 'issue')),
                 ('样例检验', False, ('no_concern', 'manual_required', 'no_concern')),
                 ('全部正常的合成对象', False, ('no_concern', 'no_concern', 'no_concern'))]
        for index, (label, gap, codes) in enumerate(specs):
            obj, report = self.table_check_report(label, index=index, gap=gap, codes=codes)
            self.insert_check_items(profile, index, obj=obj, report=report, unadopted=index == 2)
        result = self.finish_check_items()
        doc, book = self.read_check_items_artifacts(result)
        word = word_text(doc)
        self.assertIn('有问题 1 份，需人工核对 3 份，未完成 3 份，未见问题 1 份', word)
        self.assertIn('另有 1 份资料整份未完成', word)
        self.assertIn('原表 · 第 7 行', word)
        self.assertIn('理由与原文见第 1 份单份结果', word)
        self.assertIn('原表行缺少分组号', word)
        self.assertIn('样例收费', word)
        self.assertIn('样例检验', word)
        self.assertNotIn('未采纳对象', word)
        self.assertNotIn('全部正常的合成对象', word)
        self.assertNotIn('合成摘录', word)
        self.assertNotIn('合成摘录', str([list(sheet.values) for sheet in book]))
        self.assertEqual(list(book['按方面汇总'].values)[1], ('检查1', 1, 1, 0, 0))
        self.assertEqual(list(book['发现的问题'].values)[0], ('资料', '对象', '方面', '结论', '理由', '建议', '出处'))
        self.assertEqual(list(book['需人工核对'].values)[0], list(book['发现的问题'].values)[0])
        self.assertEqual(list(book['逐份结论'].values)[5][:2], ('第 5 份', '未见问题'))
        with get_conn() as conn:
            self.assertTrue(reports.report_matches(conn, self.parent, user_id=self.owner, role='member',
                                                   require_confirmation=False))
            self.assertTrue(reports.confirm_report(conn, self.parent, user_id=self.owner, role='member')['confirmed'])
        self.update("""UPDATE workflow_v2_iteration_items SET result_json=NULL WHERE parent_run_id=%s AND item_index=0""",
                    (self.parent,))
        self.assertFalse(self.get()['confirmed'])

    def test_reader_verified_issues_and_filtered_export_leave_report_snapshot_unchanged(self):
        from app.api.v1.skill_runs import export_result_view_endpoint
        from app.schemas.auth import CurrentUser
        from app.services import skill_result_view_service as views
        from openpyxl import load_workbook

        profile = self.set_check_items_version(count=4)
        valid, manual, bad_input, bad_seal = ('收费资料甲', '检查资料乙', '收费资料丙', '检查资料丁')
        ids = []
        for index, name in enumerate((valid, manual, bad_input, bad_seal)):
            codes = ('no_concern' if name == manual else 'issue', 'manual_required', None)
            obj, report = self.table_check_report(name, index=index, codes=codes)
            cid = self.insert_check_items(profile, index, obj=obj, report=report)
            ids.append(cid)
        self.update('UPDATE general_runs SET inputs_json=%s WHERE run_id=%s', ('{"changed":true}', ids[2]))
        self.update('UPDATE general_runs SET trace_json=%s WHERE run_id=%s', ('{}', ids[3]))
        before = self.finish_check_items()
        with get_conn() as conn:
            row = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (ids[0],))
            saved = fetch_one(conn, 'SELECT * FROM workflow_v2_iteration_items WHERE parent_run_id=%s AND item_index=0', (self.parent,))
            version = fetch_one(conn, 'SELECT output_schema_json FROM skill_versions WHERE skill_version_id=%s', (self.child_version,))
            self.assertIsNotNone(views._verified_display_report(saved, row, version))
            self.assertEqual(views._verified_display_report(saved, row, version),
                             views._verified_display_report(saved, {**row, 'trace_json': json.loads(row['trace_json'])}, version))
            result = views.batch_view(conn, self.parent, user_id=self.owner, role='member', display_bucket='problem', only_pending=True)
            self.assertEqual(result['display_total'], 4)
            self.assertEqual([r.get('representative_issue') for r in result['rows']], [f'{valid} · 检查1'])
            self.assertEqual(result['display_counts']['not_finished'], 1)
            self.assertNotIn('合成资料', json.dumps(result, ensure_ascii=False))
            all_rows, shape = views.batch_rows(conn, self.parent, user_id=self.owner, role='member', reader=False)
            self.assertTrue(all('display_bucket' not in r and 'representative_issue' not in r for r in all_rows))
            actor = CurrentUser(user_id=self.owner, display_name='test', role='member', auth_method='debug')
            response = export_result_view_endpoint(self.parent, only_pending=True, display_bucket='problem',
                                                   conn=conn, current_user=actor)
            with Path(response.path).open('rb') as stream:
                values = str([list(sheet.values) for sheet in load_workbook(BytesIO(stream.read()))])
            self.assertIn(valid, values)
            self.assertNotIn(manual, values)
            self.assertNotIn(bad_input, values)
            self.assertNotIn(bad_seal, values)
            self.assertTrue(reports.confirm_report(conn, self.parent, user_id=self.owner, role='member')['confirmed'])
        self.assertEqual(self.get()['snapshot_hash'], before['snapshot_hash'])

    def test_report_download_rechecks_live_table_source_access(self):
        profile = self.set_check_items_version()
        obj, report = self.table_check_report()
        self.insert_check_items(profile, 0, obj=obj, report=report)
        first = self.finish_check_items()
        with patch('app.services.table_review_service.read_access', return_value=(True, 'revoked')), get_conn() as conn:
            for path in (first['docx_path'], first['xlsx_path']):
                with self.assertRaises(ValueError):
                    resolve_accessible_artifact_path(conn, run_id=self.parent, artifact_path=path,
                                                     user_id=self.owner, role='member')

    def test_snapshot_excel_includes_live_reviews_for_table_items(self):
        from openpyxl import load_workbook
        from app.api.v1 import chat
        from app.services import result_item_review_service as reviews

        obj, _ = self.table_check_report()
        self.update("""UPDATE general_runs SET inputs_json=
            jsonb_set(inputs_json::jsonb, '{_table_review,item_count}', '1')::text WHERE run_id=%s""", (self.parent,))
        self.insert_check_items('user_table_review/v1', 0, obj=obj)
        saved = dict(result=dict(verdict='需人工', findings=[
            dict(check_label='合成检查', verdict='需人工', reason='合成缺口')]))
        self.update("""UPDATE workflow_v2_iteration_items SET result_json=%s,status='success'
            WHERE parent_run_id=%s AND item_index=0""", (json.dumps(saved), self.parent))
        report = self.finish_check_items()
        with get_conn() as conn:
            review = reviews.read(conn, self.parent, user_id=self.owner, role='member', item_index=0)['items'][0]
            reviews.save(conn, self.parent, user_id=self.owner, role='member', item_index=0,
                         item_key=review['item_key'], item_hash=review['item_hash'],
                         expected_revision=0, status='resolved', note='合成逐项复核')
            conn.commit()
        client = self.batch_report_client()
        client.app.include_router(chat.router)
        url = f'/chat/artifacts/{self.parent}/{report["xlsx_path"]}'
        with patch.object(chat, 'get_conn', get_conn):
            response = client.get(url)
            self.assertEqual(response.status_code, 200, response.text[:150] if response.status_code != 200 else '')
            workbook = load_workbook(BytesIO(response.content))
            self.addCleanup(workbook.close)
            self.assertIn('复核处理', workbook.sheetnames)
            self.assertEqual(workbook['复核处理']['D2'].value, '已处理')
            self.assertEqual(workbook['复核处理']['E2'].value, '合成逐项复核')
            with patch('app.services.table_review_service.read_access', return_value=(True, 'revoked')):
                self.assertEqual(client.get(url).status_code, 404)

    def test_saved_report_only_offers_confirmation_to_its_owner_with_write_access(self):
        self.finish_check_items()
        self.assertTrue(self.get()['can_confirm'])
        self.assertFalse(self.get(admin=True)['can_generate'])
        self.assertFalse(self.get(admin=True)['can_confirm'])
        with get_conn() as conn:
            read_only = reports.get_report(conn, self.parent, user_id=self.owner, role='viewer')
            self.assertFalse(read_only['can_confirm'])
            with self.assertRaises(ResultViewError) as denied:
                reports.confirm_report(conn, self.parent, user_id=self.admin, role='admin')
            self.assertEqual(denied.exception.status, 403)
            confirmed = reports.confirm_report(conn, self.parent, user_id=self.owner, role='member')
            self.assertTrue(confirmed['confirmed'])

    def test_table_source_from_standalone_child_requires_the_frozen_item_binding(self):
        from fastapi import HTTPException
        from app.services.table_review_service import item_source_table

        profile = self.set_check_items_version()
        obj, report = self.table_check_report()
        child = self.insert_check_items(profile, 0, report=report, obj=obj)
        projection = {'sheet': '原表'}
        with patch('app.services.table_review_entry_service.frozen_source_table', return_value=projection) as source:
            with get_conn() as conn:
                selected = item_source_table(conn, child, 'current', user_id=self.owner, role='member')
                self.assertEqual(selected, {'source_table': projection})
                self.assertEqual(source.call_args.args[2], obj)
            source.reset_mock()
            self.update("UPDATE general_runs SET options_json=%s WHERE run_id=%s", (json.dumps({
                '_table_object_binding': {'parent_run_id': 'another-parent', 'item_key': obj['item_key']}}), child))
            with get_conn() as conn, self.assertRaises(HTTPException) as denied:
                item_source_table(conn, child, 'current', user_id=self.owner, role='member')
            self.assertEqual(denied.exception.status_code, 404)
            source.assert_not_called()

    def test_check_items_table_keeps_charge_code_and_independent_review_reason(self):
        profile = self.set_check_items_version()
        obj, report = self.table_check_report()
        item = report['items'][1]
        reason = '登记了收费编码 E1234。'
        advice = '请核对收费编码 E1234。'
        conflict = '同一对象检查项收到冲突结果，保留首条并需人工核实'
        item.update(reason=reason, recommendation=advice)
        item['basis'][0]['source_ref'] = 'table_synthetic'
        review_reasons = [reason.rstrip('。'), '需要人工核对，原因见该项', conflict, conflict + '。']
        for entry in (item, report['evidence_floor']['findings'][1]):
            entry['review_reasons'] = review_reasons
            entry['gap_reasons'].append('result_conflict')
        self.insert_check_items(profile, 0, obj=obj, report=report)

        doc, book = self.read_check_items_artifacts(self.finish_check_items())
        self.assertIn(reason + conflict + '。', word_text(doc))
        self.assertIn(advice, word_text(doc))
        self.assertEqual(list(book['需人工核对'].values)[1][4:6], (reason + conflict + '。', advice))

    def test_check_items_records_omit_rejected_text_and_respect_scope(self):
        profile = self.set_check_items_version(records=True, count=4)
        for index in range(4):
            report = self.record_check_report(index, excluded=index == 1, empty=index == 2)
            child_id = self.insert_check_items(profile, index, report=report, trace_floor={} if index == 3 else None)
            self.make_record_binding(index, child_id)
        # The production evidence and identity filters run against the real rows.
        result = self.finish_check_items()
        doc, book = self.read_check_items_artifacts(result)
        word = word_text(doc)
        self.assertIn('有问题 1 份，未完成 2 份', word)
        self.assertIn('无适用对象 1 份、范围外 1 份', word)
        self.assertIn('样例用药', word)
        self.assertIn('未找到，未采用', word)
        self.assertIn('这份检查结果未能核对', word)
        self.assertNotIn('拒绝后不得进入汇总的理由', word)
        self.assertNotIn('合成原行1', word)
        self.assertIn('保存的检查理由见本条原文 · 第 1 页。', word)
        self.assertEqual(list(book['发现的问题'].values)[0], ('资料', '对象', '方面', '结论', '理由', '建议', '出处'))
        self.assertEqual(list(book['发现的问题'].values)[1][4], '保存的检查理由见本条原文 · 第 1 页。')
        self.assertEqual(list(book['按方面汇总'].values)[3], ('检查3', 0, 0, 0, 1))
        with get_conn() as conn:
            event = fetch_one(conn, 'SELECT payload_json FROM general_run_events WHERE run_id=%s', (self.parent,))
            self.assertNotIn('样例用药', event['payload_json'])
            self.assertNotIn('保存的检查理由', json.dumps(result, ensure_ascii=False))
        with patch('app.services.batch_check_service.batch_read_access', return_value=(True, 'revoked')):
            with self.assertRaises(ResultViewError) as denied:
                self.get()
            self.assertEqual(denied.exception.status, 403)

    def test_saved_reference_lookup_gap_survives_batch_word_and_excel(self):
        profile = self.set_check_items_version(records=True, count=1)
        report = self.record_check_report(0)
        entry = '/library?label_action=search&q=synthetic'
        notice = '未取得章节：禁忌。未核对的内容需人工核对。'
        report['preparation_coverage'] = dict(reference_lookups=[dict(id='l', adapter='drug-label',
            sections=['禁忌'], check_ids=['c2'], identities=[dict(object_ids=[report['items'][1]['object_id']],
                state='unavailable', sections_missing=['禁忌'], notice=notice,
                review_entry=dict(label='去说明书库核对', href=entry),
                selection=dict(doc_id='restricted-candidate-id', card_hash='restricted-card-hash'))])])
        child = self.insert_check_items(profile, 0, report=report)
        self.make_record_binding(0, child)

        doc, book = self.read_check_items_artifacts(self.finish_check_items())
        rows = [r for r in list(book['未完成的检查项'].values)[1:] if r[2] == '检查2']
        self.assertTrue(any(notice in r[4] and entry in r[6] for r in rows), rows)
        word = word_text(doc)
        self.assertIn(notice, word)
        self.assertIn(entry, word)
        self.assertNotIn('restricted-candidate-id', word + str(rows))
        self.assertNotIn('restricted-card-hash', word + str(rows))

    def test_partial_reference_gap_preserves_adopted_clear_result_in_summary_and_exports(self):
        from app.services.check_items_batch_report import read_summary

        profile = self.set_check_items_version(records=True, count=2)
        notice = '缺少一个参考章节，需要核对。'
        entry = '/library?file_id=synthetic&reference_source=1'
        for index in range(2):
            report = self.record_check_report(index, clear=True)
            item = report['items'][0]
            self.assertEqual(item['conclusion_code'], 'no_concern')
            if index == 0:
                report['preparation_coverage'] = dict(reference_lookups=[dict(id='lookup', check_ids=['c1'],
                    identities=[dict(object_ids=[item['object_id']], state='found', sections_missing=['合成章节'],
                        notice=notice, review_entry=dict(label='核对参考资料', href=entry))])])
            child = self.insert_check_items(profile, index, report=report)
            self.make_record_binding(index, child)
        with get_conn() as conn:
            parent, schema, _ = reports._parent(conn, self.parent, user_id=self.owner, role='member')
            summary = read_summary(conn, parent, schema['result_contract'], profile, user_id=self.owner)
        self.assertEqual((summary.counts['clear'], summary.counts['manual'], summary.counts['unfinished']), (2, 0, 0))
        self.assertIn(notice, summary.objects[0][2])
        self.assertIn(entry, summary.objects[0][2])
        self.assertEqual(summary.objects[1][1:], ('未见问题', '部分出处仍需核对，详见单份结果。'))
        self.assertEqual(summary.aspects[0], ['检查1', 0, 0, 0, 0])
        self.assertIn(entry, summary.details['reference_review'][0][6])
        doc, book = self.read_check_items_artifacts(self.finish_check_items())
        self.addCleanup(book.close)
        rows = list(book['参考资料待核对'].values)[1:]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][3], '未见问题')
        self.assertIn(notice, rows[0][4])
        self.assertIn(entry, rows[0][6])
        word = word_text(doc)
        self.assertIn('未见问题', word)
        self.assertIn(notice, word)
        self.assertIn(entry, word)

    def test_member_keeps_saved_report_but_loses_access_to_its_reference_content(self):
        from dataclasses import replace
        from urllib.parse import parse_qs, urlsplit
        from fastapi import HTTPException
        from app.api.v1 import kb, library, text_supplements
        from app.core.config import get_settings
        from app.schemas.auth import CurrentUser
        from app.services.packet_layered_evidence import finding, provenance
        from app.services import skill_run_router_service as runs

        self.enterContext(patch.object(runs, 'get_settings', return_value=replace(runs.get_settings(), feature_general_engine=True)))

        profile = self.set_check_items_version(records=True, count=1)
        report = self.record_check_report(0)
        file_id, doc_id = 'reference-file-' + uuid4().hex, 'private-card-' + uuid4().hex
        storage_key = file_id + '.txt'
        original_bytes = b'synthetic reference original'
        path = get_settings().storage_root / storage_key
        path.write_bytes(original_bytes)
        self.addCleanup(path.unlink, missing_ok=True)
        now = utc_now_iso()
        self.update("""INSERT INTO files(file_id,original_name,file_sha256,file_size_bytes,source_channel,
            created_at,owner_user_id,visibility_scope,storage_backend,lifecycle_status,storage_key)
            VALUES(%s,'restricted-source.txt','test',%s,'library_upload',%s,%s,'user','local','active',%s)""",
            (file_id, len(original_bytes), now, self.owner, storage_key))
        self.update("INSERT INTO documents(document_id,owner_kind,created_at) VALUES(%s,'knowledge',%s)", (doc_id, now))
        self.update("""INSERT INTO kb_documents(doc_id,doc_title,doc_type,source_file_id,
            source_channel,upload_status,parse_status,index_status,is_searchable,created_at,kb_tier,owner_user_id)
            VALUES(%s,'restricted-candidate-title','other',%s,'library_upload','success','success','success',TRUE,%s,'system',%s)""",
            (doc_id, file_id, now, self.other))
        parsed_text = 'synthetic recognized paragraph'
        self.update(
            "INSERT INTO kb_chunks(kb_chunk_id,doc_id,chunk_order,page_no,chunk_text,created_at) "
            "VALUES(%s,%s,0,1,%s,%s)", (str(uuid4()), doc_id, parsed_text, now),
        )
        href = f'/library?file_id={file_id}&reference_source=1'
        item = report['items'][0]
        original = dict(role='reference_original', source_ref='restricted-source-ref', document_name='restricted-candidate-title',
            quote='restricted-original-text', doc_id=doc_id, reference_lookup=dict(provider='hospital', adapter='drug-label',
                id='l', section='禁忌', level_text='本院已确认说明书', review_entry=dict(label='查看本院说明书原文', href=href)))
        item['basis'].append(original)
        item['reason'] = 'restricted-item-reason'
        item.update(provenance(report['coverage_snapshot']['packet_v2'], item['check_id'], item['basis']))
        report['evidence_floor']['findings'][0] = finding(item)
        report['preparation_coverage'] = dict(reference_lookups=[dict(id='l', check_ids=['c1'], identities=[dict(
            object_ids=[item['object_id']], state='found', sections_delivered=['禁忌'], selection=dict(candidates=[dict(
                doc_id=doc_id, card_hash='restricted-card-hash', source_snapshot={'private': 'restricted-source-snapshot'})]))])])
        child = self.insert_check_items(profile, 0, report=report, output='restricted-item-reason\nrestricted-original-text')
        self.make_record_binding(0, child)
        self.update("""UPDATE general_runs SET run_purpose='production_review',
            trace_json=json_build_object('agent_trace',trace_json::json)::text WHERE run_id=%s""", (child,))
        self.update("UPDATE files SET source_channel='patient_record_upload' WHERE file_id=%s", (child + '-file',))
        args = dict(user_id=self.owner, role='member', department=None, is_department_head=False)
        secrets = (doc_id, 'restricted-item-reason', 'restricted-original-text', 'restricted-candidate-title',
                   'restricted-card-hash', 'restricted-source-snapshot')
        with get_conn() as conn:
            before = runs.get_skill_run_detail(conn, child, **args)
            # While the member may read the card now, the item keeps its reason and original;
            # unselected candidates and the frozen card snapshot stay private.
            shown = before['analysis_result']['patient_record_report_view']['items'][0]
            self.assertEqual(shown['reason'], 'restricted-item-reason')
            self.assertEqual(shown['basis'][-1]['quote'], 'restricted-original-text')
            for secret in ('restricted-card-hash', 'restricted-source-snapshot'):
                self.assertNotIn(secret, str(before))
            view = before['analysis_result']['patient_record_report_view']
            link = view['items'][0]['basis'][-1]['reference_lookup']['review_entry']['href']
            self.assertEqual(link, href)
            locator = parse_qs(urlsplit(link).query)
            file_args = dict(file_id=locator['file_id'][0], reference_source=locator['reference_source'] == ['1'],
                             conn=conn, user_id=self.owner, is_admin=False)
            self.assertEqual(library.get_file(**file_args)['data']['file_id'], file_id)

        def db():
            with get_conn() as conn:
                yield conn

        app = FastAPI()
        app.include_router(library.router)
        app.include_router(kb.router)
        actor = CurrentUser(self.owner, 'member', '', 'session')
        app.dependency_overrides.update({library.get_db: db, library.get_current_user: lambda: actor})
        http = TestClient(app)
        http.headers['If-Match'] = '0'
        self.addCleanup(http.close)
        route = f'/library/files/{file_id}'
        reference = dict(reference_source='true')
        self.assertEqual(http.get(route, params=reference).status_code, 200)
        # Use real storage and legacy parsed text. Stub the derived artifact readers
        # so the route test exercises authorization independently of parser fixtures.
        for name, payload in (
            ('get_document_structure', {'text': parsed_text}),
            ('get_table_content', {'text': parsed_text}),
            ('get_figure_content', {'text': parsed_text}),
            ('get_structure_candidate', {}),
            ('render_structure_candidate_asset', (parsed_text.encode(), 'fixture-hash')),
            ('render_figure_asset', (parsed_text.encode(), 'fixture-hash')),
        ):
            self.enterContext(patch.object(library, name, return_value=payload))
        endpoints = (
            ('/download', {'inline': 'true'}, original_bytes),
            ('/download', {'inline': 'false'}, original_bytes),
            ('/text-preview', {}, original_bytes),
            ('/parsed-content', {}, parsed_text.encode()),
            ('/parsed-content', {'page_no': 1, 'limit': 1}, parsed_text.encode()),
            ('/document-structure', {}, parsed_text.encode()),
            ('/parsed-content/tables/table-1', {}, parsed_text.encode()),
            ('/parsed-content/figures/figure-1', {}, parsed_text.encode()),
            ('/parsed-content/figures/figure-1/asset', {}, parsed_text.encode()),
            ('/parsed-content/candidates/candidate-1/asset', {'full_page': 'true'}, parsed_text.encode()),
            ('/identity', {}, parsed_text.encode()),
        )
        self.enterContext(patch.object(library.identity_service, 'view', return_value={'text': parsed_text}))
        def assert_content_access(cases, *, readable):
            for method, endpoint, params, payload, expected in cases:
                with self.subTest(method=method, endpoint=endpoint, params=params, readable=readable):
                    response = http.request(method, endpoint, params={**reference, **params}, json=payload)
                    if readable:
                        self.assertEqual(response.status_code, 202 if endpoint.endswith('/structure-repairs') else 200)
                        self.assertIn(expected, response.content)
                        self.assertEqual(response.headers.get('cache-control'), 'private, no-store')
                    else:
                        self.assertEqual(response.status_code, 404)
                        self.assertEqual(response.json(), {'detail': 'FILE_NOT_FOUND'})

        member_reads = [('GET', route + path, params, None, expected) for path, params, expected in endpoints]
        assert_content_access(member_reads, readable=True)
        self.update("UPDATE files SET owner_user_id=%s WHERE file_id=%s", (self.other, file_id))
        self.assertEqual(http.get(route, params=reference).status_code, 404)
        with get_conn() as conn:
            from app.services.library_access_service import resolve_readable_doc_ids
            self.assertEqual(resolve_readable_doc_ids(conn, user_id=self.owner, requested_doc_ids=[doc_id]), [doc_id])
            with self.subTest(surface='run detail', revocation='file only'):
                after = runs.get_skill_run_detail(conn, child, **args)
                self.assertEqual(after['analysis_result']['patient_record_report_view']['items'][0]['conclusion'],
                                 item['conclusion'])
                for secret in secrets:
                    self.assertNotIn(secret, str(after))
        self.update("UPDATE files SET owner_user_id=%s WHERE file_id=%s", (self.owner, file_id))
        self.update("UPDATE kb_documents SET kb_tier='personal' WHERE doc_id=%s", (doc_id,))
        with get_conn() as conn:
            after = runs.get_skill_run_detail(conn, child, **args)
            self.assertEqual(after['analysis_result']['patient_record_report_view']['items'][0]['conclusion'], item['conclusion'])
            for secret in secrets:
                self.assertNotIn(secret, str(after))
            with self.assertRaises(HTTPException) as denied:
                library.get_file(**dict(file_args, conn=conn))
            self.assertEqual(denied.exception.status_code, 404)
        with self.subTest(surface='MCP task status', revocation='document only'):
            import asyncio
            from app.mcp.identity import McpIdentity
            from app.mcp.tools import register_tools
            from tests.unit.test_mcp_upload_file import _FakeMCP

            mcp = _FakeMCP()
            register_tools(mcp)
            identity = McpIdentity('binding', 'feishu', 'synthetic', self.owner, 'member', None, 'feishu:synthetic')
            with get_conn() as conn, patch('app.mcp.tools._get_conn', return_value=conn), \
                    patch('app.mcp.tools._get_mcp_context', return_value={}), \
                    patch('app.mcp.tools._mcp_tool_precheck', return_value=identity), \
                    patch('app.mcp.tools.write_audit_log_safe'), patch('app.core.database.get_pool'):
                status = asyncio.run(mcp.tools['get_general_task_status'](run_id=child))
            self.assertEqual(status['output_object']['items'][0]['conclusion'], item['conclusion'])
            for secret in secrets:
                self.assertNotIn(secret, json.dumps(status, ensure_ascii=False, default=str))
        assert_content_access(member_reads, readable=False)
        self.assertEqual(http.get(route).status_code, 200)
        doc, book = self.read_check_items_artifacts(self.finish_check_items())
        exported = word_text(doc) + str(list(book['发现的问题'].values))
        self.assertIn(href, exported)
        for secret in secrets:
            self.assertNotIn(secret, exported)

        # Admins retain tier access by design. Remove the document from the
        # readable set through its availability while leaving the file active.
        self.update("UPDATE files SET visibility_scope='system' WHERE file_id=%s", (file_id,))
        actor = CurrentUser(self.admin, 'admin', '', 'session')
        self.assertEqual(http.get(route, params=reference).status_code, 200)
        marker = {'text': parsed_text}
        for module, name, value in (
            (library, 'get_structure_repair', marker),
            (library, 'create_table_structure_repair', marker),
            (library, 'create_figure_graph_structure_repair', marker),
            (library, 'review_figure_structure', marker),
            (library.identity_service, 'mutate', marker),
            (library.source_version_service, 'mutate_version', marker),
            (kb, 'get_retrieval_diagnostics', marker),
            (kb, 'preview_retrieval', marker),
            (text_supplements.service, 'list_document', marker),
            (text_supplements.service, 'editor', marker),
            (text_supplements.service, 'page_image', ({'sha256': 'fixture-hash'}, parsed_text.encode())),
            (text_supplements.service, 'trace', marker),
            (text_supplements.service, 'draft_detail', marker),
            (text_supplements.service, 'save_draft', marker),
            (text_supplements.service, 'body_versions', marker),
            (text_supplements.service, 'rollback_preview', marker),
            (text_supplements.service, 'revert_draft', marker),
        ):
            self.enterContext(patch.object(module, name, return_value=value))
        kb_route = f'/kb/documents/{doc_id}'
        doc_route = f'/library/documents/{doc_id}'
        supplement = doc_route + '/text-supplements'
        pair = {'parse_run_id': 'parse-1', 'projection_id': 'projection-1'}
        repair = {'expected_parse_run_id': 'parse-1', 'expected_document_ir_hash': 'ir-1',
                  'expected_raw_artifact_hash': 'raw-1'}
        draft = {
            'base': {'file_id': file_id, 'source_file_sha256': 'file-sha', 'base_parse_run_id': 'parse-1',
                     'base_projection_id': 'projection-1', 'base_document_ir_hash': 'ir-1', 'raw_artifact_hash': 'raw-1'},
            'page_no': 1, 'operation_kind': 'correct', 'text': 'example',
        }
        admin_reads = (
            ('GET', route + '/parsed-content/structure-repairs/repair-1', {}, None, parsed_text.encode()),
            ('POST', route + '/parsed-content/structure-repairs', {},
             {**repair, 'source_item_id': 'candidate-1', 'expected_candidate_hash': 'candidate-hash', 'matrix': []},
             parsed_text.encode()),
            ('POST', route + '/parsed-content/figures/figure-1/structure-repairs', {},
             {**repair, 'expected_graph_hash': 'graph-1', 'expected_asset_hash': 'asset-1',
              'nodes': [{'node_id': node, 'node_kind': 'process', 'text': node} for node in ('a', 'b')],
              'edges': [{'edge_id': 'edge-1', 'from_node_id': 'a', 'to_node_id': 'b', 'condition_label': ''}]},
             parsed_text.encode()),
            ('POST', route + '/parsed-content/figures/figure-1/structure-review', {},
             {'expected_parse_run_id': 'parse-1', 'expected_graph_hash': 'graph-1', 'decision': 'accepted'},
             parsed_text.encode()),
            ('POST', route + '/identity', {}, {'action': 'extract', 'operation_id': 'identity-1'}, parsed_text.encode()),
            ('POST', route + '/identity-version', {},
             {'action': 'exclude', 'operation_id': 'version-1', 'reason': 'test'}, parsed_text.encode()),
            ('GET', kb_route + '/chunks', {}, None, parsed_text.encode()),
            ('GET', kb_route + '/retrieval-diagnostics', {'view': 'children'}, None, parsed_text.encode()),
            ('POST', kb_route + '/retrieval-diagnostics/preview', {}, {'query': 'example'}, parsed_text.encode()),
            ('GET', kb_route + '/download', {}, None, original_bytes),
            ('GET', supplement, {}, None, parsed_text.encode()),
            ('GET', supplement + '/editor', {}, None, parsed_text.encode()),
            ('GET', supplement + '/page-image', {'render_id': 'render-1'}, None, parsed_text.encode()),
            ('GET', supplement + '/trace', {'page_no': 1, **pair}, None, parsed_text.encode()),
            ('GET', supplement + '/draft-1', {}, None, parsed_text.encode()),
            ('POST', supplement, {}, draft, parsed_text.encode()),
            ('PATCH', supplement + '/draft-1', {}, {'expected_revision': 1, 'draft': draft}, parsed_text.encode()),
            ('POST', supplement + '/draft-1/revert-draft', {},
             {'operation_id': 'draft-1:1', 'expected_active_pair': pair}, parsed_text.encode()),
            ('GET', doc_route + '/body-versions', {}, None, parsed_text.encode()),
            ('POST', doc_route + '/body-versions/rollback-preview', {},
             {'target_pair': pair, 'expected_active_pair': pair}, parsed_text.encode()),
        )
        assert_content_access(admin_reads, readable=True)
        self.update("UPDATE kb_documents SET is_searchable=FALSE WHERE doc_id=%s", (doc_id,))
        self.assertEqual(http.get(route).status_code, 200)
        assert_content_access(admin_reads, readable=False)

    def test_public_packet_reason_and_excel_keep_accepted_prose_and_hide_hard_rejection(self):
        from app.services.skill_result_view_service import result_reader_view
        from app.services.table_review_export_service import check_items_workbook_bytes
        from openpyxl import load_workbook

        report = self.record_check_report(0)
        raw_text = '拒绝后不得进入汇总的理由'
        self.assertIn(raw_text, report['items'][1]['reason'])
        for role in ('member', 'admin'):
            with self.subTest(role=role):
                visible = result_reader_view({'output_object': report}, role=role)['output_object']
                self.assertNotIn(raw_text, str(visible))
                self.assertNotIn('拒绝的引用', str(visible))
                self.assertIn('保存的检查理由', visible['items'][0]['reason'])
                self.assertIn('source_ref_unknown_or_unsent', str(visible['items'][1]['rejected_citations']))
                book = load_workbook(BytesIO(check_items_workbook_bytes(report, technical=role == 'admin')))
                values = str([list(sheet.values) for sheet in book])
                self.assertNotIn(raw_text, values)
                self.assertIn('保存的检查理由', values)
        # An unadopted answer with an ordinary format problem retains its legal review prose.
        unadopted = dict(report['items'][1], adoption_status='not_adopted', rejected_citations=[],
                         raw_answer={'reason': '本次提交格式需修正'})
        reader = result_reader_view(unadopted, role='member')
        self.assertEqual(reader['raw_answer']['reason'], '本次提交格式需修正')
        self.assertIn(raw_text, report['items'][1]['reason'])

    def test_u44_record_representative_loses_its_link_when_access_is_revoked(self):
        from app.services.general_task_service import build_skill_version_snapshot
        from app.services.skill_result_view_service import batch_view
        from tests.support.packet_v2 import version

        profile = self.set_check_items_version(records=True, count=2)
        snapshot = build_skill_version_snapshot(dict(version(), skill_id=self.skill, skill_version_id=self.child_version))
        self.assertNotIn('output_schema_json', snapshot)
        self.assertNotIn('output_schema', snapshot)
        self.assertIn('result_contract', snapshot['_material_plan_snapshot']['output_schema'])
        child_ids = []
        for index, label in enumerate(('可读检查对象', '撤权后不得出现的对象')):
            report = self.record_check_report(index, label)
            cid = self.insert_check_items(profile, index, report=report)
            self.make_record_binding(index, cid)
            self.update('UPDATE general_runs SET skill_version_snapshot_json=%s WHERE run_id=%s',
                        (json.dumps(snapshot), cid))
            child_ids.append(cid)
        with patch('app.services.batch_check_service.item_record_readable', side_effect=lambda c, item, a, u: item['item_index'] == 0):
            with get_conn() as conn:
                view = batch_view(conn, self.parent, user_id=self.owner, role='member')
        first, second = view['rows']
        self.assertIn('可读检查对象 · ', first['representative_issue'])
        self.assertIsNone(second.get('representative_issue'))
        self.assertIsNone(second['child_run_id'])
        self.assertNotIn(child_ids[1], str(view))
        self.assertNotIn('撤权后不得出现的对象', str(view))

    def test_u44_current_packet_report_checks_all_child_aliases_before_publishing_a_problem(self):
        from app.services.general_task_service import build_skill_version_snapshot
        from app.services.skill_result_view_service import _verified_display_report, batch_view
        from tests.support.packet_v2 import version

        profile = self.set_check_items_version(records=True, count=2)
        snapshot = build_skill_version_snapshot(dict(version(), skill_id=self.skill, skill_version_id=self.child_version))
        child_ids = []
        for index, label in enumerate(('可核验对象', '编号冲突对象')):
            report = self.record_check_report(index, label)
            child = self.insert_check_items(profile, index, report=report)
            self.make_record_binding(index, child)
            self.update('UPDATE general_runs SET skill_version_snapshot_json=%s WHERE run_id=%s',
                        (json.dumps(snapshot), child))
            child_ids.append(child)
        self.update('UPDATE workflow_v2_iteration_items SET result_json=%s WHERE parent_run_id=%s AND item_index=1',
                    (json.dumps(dict(result=dict(child_run_id=child_ids[1]), child_run=dict(run_id=child_ids[0]))), self.parent))
        with patch('app.services.batch_check_service.item_record_readable', return_value=True), get_conn() as conn:
            saved = fetch_one(conn, 'SELECT * FROM workflow_v2_iteration_items WHERE parent_run_id=%s AND item_index=0', (self.parent,))
            child = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (child_ids[0],))
            self.assertIsNotNone(_verified_display_report(saved, child, None))
            visible = batch_view(conn, self.parent, user_id=self.owner, role='member')
        first, conflicting = visible['rows']
        self.assertEqual(first['display_bucket'], 'problem')
        self.assertEqual(first['representative_issue'], '可核验对象 · 检查1')
        self.assertEqual(conflicting['display_bucket'], 'completed')
        self.assertTrue(conflicting['result_unverified'])
        self.assertEqual(conflicting['reasons'], ['这份检查结果未能核对。'])
        for key in ('child_run_id', 'view', 'representative_issue', 'review_pending_count', 'review_scope'):
            self.assertIsNone(conflicting.get(key), key)
        self.assertEqual(visible['display_counts']['problem'], 1)
        for malformed in ([], {'child_run': []}, {'result': {'child_run_id': 12}}):
            with self.subTest(malformed=malformed):
                self.update('UPDATE workflow_v2_iteration_items SET result_json=%s WHERE parent_run_id=%s AND item_index=1',
                            (json.dumps(malformed), self.parent))
                with patch('app.services.batch_check_service.item_record_readable', return_value=True), get_conn() as conn:
                    row = batch_view(conn, self.parent, user_id=self.owner, role='member')['rows'][1]
                self.assertTrue(row['result_unverified'])
                self.assertNotIn('representative_issue', row)

    def test_check_items_does_not_finalize_old_snapshot_after_rendering(self):
        from app.services.report_blueprint_batch import word
        profile = self.set_check_items_version()
        obj, report = self.table_check_report()
        self.insert_check_items(profile, 0, obj=obj, report=report)
        self.request(trigger='auto')
        old = self.enqueue.await_args.args[1]

        def continued(*args, **kwargs):
            data = word(*args, **kwargs)
            self.update("UPDATE general_runs SET status='queued',ended_at=NULL WHERE run_id=%s", (self.parent,))
            self.assertEqual(self.get()['status'], 'waiting')
            self.update("UPDATE general_runs SET status='success',ended_at=%s WHERE run_id=%s", (utc_now_iso(), self.parent))
            self.request(trigger='auto')
            return data

        with patch('app.services.report_blueprint_batch.word', side_effect=continued):
            reports.run_report(self.parent, old)
        self.assertEqual(self.get()['status'], 'pending')
        self.assertIsNone(self.get()['docx_path'])
        reports.run_report(self.parent, self.enqueue.await_args.args[1])
        self.assertEqual(self.get()['status'], 'done')

    def test_failed_optional_analysis_keeps_standard_download_and_confirmation(self):
        profile = self.set_check_items_version(analysis=True)
        obj, report = self.table_check_report()
        self.insert_check_items(profile, 0, obj=obj, report=report)
        self.request()
        with patch('app.services.general_task_service._call_llm_with_tools', side_effect=TimeoutError) as model:
            reports.run_report(self.parent, self.enqueue.await_args.args[1])
            model.assert_called_once()
        result = self.get()
        self.assertEqual(result['status'], 'done', result)
        self.assertTrue(result['can_confirm'])
        self.assertIn('分析未生成', result['reason'])
        doc, book = self.read_check_items_artifacts(result)
        self.assertIn('本节未生成。', word_text(doc))
        self.assertNotIn('可重新生成', word_text(doc))
        self.assertIn('发现的问题', book.sheetnames)
        response = self.batch_report_client().post(f'/skill-runs/{self.parent}/batch-report/confirm')
        self.assertEqual(response.status_code, 200)

    def test_exhausted_parent_budget_blocks_paid_reports_and_keeps_saved_results(self):
        from tempfile import TemporaryDirectory
        from tests.unit.test_general_task_model_route import _settings

        profile = self.set_check_items_version(analysis=True)
        self.update("""UPDATE general_runs SET options_json=%s, run_purpose='production_review' WHERE run_id=%s""",
                    (json.dumps({'_runtime_input_pool': {'limits': {'C': 100}, 'estimated': 100,
                                                        'actual': 100, 'attempts': 1}}), self.parent))
        obj, report = self.table_check_report()
        child = self.insert_check_items(profile, 0, obj=obj, report=report)
        client = self.batch_report_client()
        path = f'/skill-runs/{self.parent}'
        before = client.get(path + '/result-view/items')
        self.assertEqual(before.status_code, 200, before.text)
        self.assertEqual(before.json()['data']['rows'][0]['child_run_id'], child)
        self.assertEqual(client.post(path + '/batch-report').status_code, 200)
        with TemporaryDirectory() as directory, \
             patch('app.services.general_task_service.get_settings', return_value=_settings(directory)), \
             patch('app.services.general_task_service.guarded_post', side_effect=AssertionError('provider called')) as provider:
            reports.run_report(self.parent, self.enqueue.await_args.args[1])
            provider.assert_not_called()
        result = self.get()
        self.assertEqual(result['status'], 'done', result)
        self.assertIn('分析未生成', result['reason'])
        after = client.get(path + '/result-view/items')
        self.assertEqual(after.json(), before.json())

    def test_check_items_second_file_failure_does_not_publish_report(self):
        from app.services.batch_export_presentation import register_export
        profile = self.set_check_items_version()
        obj, report = self.table_check_report()
        self.insert_check_items(profile, 0, obj=obj, report=report)
        self.request()

        def register(*args, **kwargs):
            if 'filename' not in kwargs:
                raise OSError('synthetic second-file failure')
            return register_export(*args, **kwargs)

        with patch('app.services.batch_export_presentation.register_export', side_effect=register):
            reports.run_report(self.parent, self.enqueue.await_args.args[1])
        result = self.get()
        self.assertEqual(result['status'], 'failed')
        self.assertIsNone(result['docx_path'])
        self.assertIsNone(result['xlsx_path'])
        self.request()
        reports.run_report(self.parent, self.enqueue.await_args.args[1])
        self.assertEqual(self.get()['status'], 'done')

    def test_check_items_parent_child_binding_failure_fails_entire_report(self):
        profile = self.set_check_items_version()
        obj, report = self.table_check_report()
        child = self.insert_check_items(profile, 0, obj=obj, report=report)
        self.update("UPDATE general_runs SET options_json='{}' WHERE run_id=%s", (child,))
        self.request()
        reports.run_report(self.parent, self.enqueue.await_args.args[1])
        self.assertEqual(self.get()['failure_code'], 'batch_report_ledger_invalid')

    def test_check_items_marks_truncated_word_and_keeps_every_workbook_row(self):
        profile = self.set_check_items_version(count=2)
        for index in range(2):
            obj, report = self.table_check_report(index=index)
            self.insert_check_items(profile, index, obj=obj, report=report)
        with patch('app.services.check_items_batch_report.WORD_LIMIT', 1):
            result = self.finish_check_items()
        self.assertTrue(result['word_truncated'])
        doc, book = self.read_check_items_artifacts(result)
        self.assertIn('完整内容见明细 Excel', word_text(doc))
        self.assertEqual([row[0] for row in list(book['发现的问题'].values)[1:]], ['第 1 份', '第 2 份'])

    def test_pr2_snapshot_fingerprint_mismatch_has_same_notice_for_owner_and_reader(self):
        from app.schemas.report_blueprint import blueprint_hash
        from app.services.report_blueprint_batch import _digest, cells_hash

        profile = self.set_check_items_version()
        obj, report = self.table_check_report()
        self.insert_check_items(profile, 0, obj=obj, report=report)
        saved = self.finish_check_items()
        with get_conn() as conn:
            parent, schema, profile = reports._parent(conn, self.parent, user_id=self.owner, role='member')
            blueprint, snapshot, current_digest = reports._blueprint_snapshot(
                conn, parent, schema, profile, user_id=self.owner, role='member')
        pr2_snapshot = _digest([snapshot.summary.snapshot_hash, snapshot.members, snapshot.fields, snapshot.checks,
                                snapshot.writing, snapshot.base_excel and cells_hash(snapshot.base_excel)])
        pr2_digest = _digest((3, blueprint_hash(blueprint), pr2_snapshot))
        self.assertNotEqual(pr2_digest, current_digest)
        self.update('UPDATE batch_reports SET snapshot_hash=%s WHERE parent_run_id=%s', (pr2_digest, self.parent))
        for role in ('member', 'viewer'):
            with self.subTest(role=role), get_conn() as conn:
                stale = reports.get_report(conn, self.parent, user_id=self.owner, role=role)
                self.assertEqual(stale['reason'], '报告内容规则已更新，请重新生成')
                self.assertEqual(stale['failure_code'], 'batch_report_stale')
                self.assertIsNone(stale['docx_path'])
                self.assertIsNone(stale['xlsx_path'])
                self.assertFalse(stale['can_confirm'])
                self.assertEqual(stale['can_generate'], role == 'member')
        with get_conn() as conn:
            with self.assertRaisesRegex(ValueError, 'ARTIFACT_ACCESS_DENIED'):
                resolve_accessible_artifact_path(conn, run_id=self.parent, artifact_path=saved['xlsx_path'],
                                                 user_id=self.owner, role='member')

    def test_check_items_stale_get_hides_paths_and_regeneration_restores_them(self):
        profile = self.set_check_items_version()
        excerpt = '合成测试中曾被引用的原句'
        obj, report = self.table_check_report(reason_excerpt=excerpt)
        child = self.insert_check_items(profile, 0, obj=obj, report=report)
        first = self.finish_check_items()
        doc, book = self.read_check_items_artifacts(first)
        self.assertIn(excerpt, word_text(doc))
        self.assertIn(excerpt, list(book['发现的问题'].values)[1][4])
        self.assertNotIn(excerpt, list(book['发现的问题'].values)[1][6])

        client = self.batch_report_client()
        route = f'/skill-runs/{self.parent}/batch-report'
        confirmation = client.post(f'{route}/confirm')
        self.assertEqual(confirmation.status_code, 200, confirmation.text)
        self.assertTrue(confirmation.json()['data']['confirmed'])

        # Continuing a child invalidates the saved revision even if the displayed
        # Word and Excel contents stay the same.
        self.update('UPDATE general_runs SET ended_at=%s WHERE run_id=%s', (utc_now_iso(), child))
        response = client.get(route)
        self.assertEqual(response.status_code, 200, response.text)
        stale = response.json()['data']
        self.assertEqual(stale['status'], 'failed')
        self.assertEqual(stale['failure_code'], 'batch_report_stale')
        self.assertEqual(stale['reason'], '报告内容规则已更新，请重新生成')
        self.assertIsNone(stale['docx_path'])
        self.assertIsNone(stale['xlsx_path'])
        self.assertFalse(stale['confirmed'])
        self.assertTrue(stale['can_generate'])
        confirmation = client.post(f'{route}/confirm')
        self.assertEqual(confirmation.status_code, 409, confirmation.text)
        self.assertEqual(confirmation.json()['detail'], 'batch_report_review_stale')
        with get_conn() as conn:
            self.assertFalse(reports.report_matches(conn, self.parent, user_id=self.owner, role='member'))

        second = self.finish_check_items()
        response = client.get(route)
        self.assertEqual(response.status_code, 200, response.text)
        regenerated = response.json()['data']
        self.assertEqual(regenerated['status'], 'done')
        for key in ('docx_path', 'xlsx_path'):
            self.assertTrue(second[key])
            self.assertEqual(regenerated[key], second[key])
            self.assertNotEqual(first[key], second[key])
        second_doc, second_book = self.read_check_items_artifacts(second)
        self.assertEqual(word_text(doc), word_text(second_doc))
        self.assertEqual(list(book['发现的问题'].values), list(second_book['发现的问题'].values))
        self.assertNotEqual(first['snapshot_hash'], second['snapshot_hash'])
        self.assertFalse(second['confirmed'])

    def test_check_items_rejects_signed_internal_identity_and_check_set_drift(self):
        from app.services.check_items_contract import validate_saved

        profile = self.set_check_items_version(count=5)
        for index, override in enumerate(({}, {'check_count': 2}, {'run_id': 'other-run'},
                                          {'version_id': 'other-version'}, {'check_count': 4})):
            obj, report = self.table_check_report(f'合成-{index}', index=index, codes=('no_concern',) * 4, **override)
            validate_saved(report)
            self.insert_check_items(profile, index, obj=obj, report=report)
        _, book = self.read_check_items_artifacts(self.finish_check_items())
        rows = list(book['逐份结论'].values)[1:]
        self.assertEqual(rows[0][1], '未见问题')
        self.assertTrue(all(row[1] == '未完成' and '未能核对' in row[2] for row in rows[1:]), rows)
        self.assertNotIn('检查4', str(list(book['按方面汇总'].values)))

    def test_check_items_only_reads_composition_gaps_from_verified_report(self):
        profile = self.set_check_items_version(count=2)
        for index, frozen_gap in enumerate((False, True)):
            obj, report = self.table_check_report(f'合成-{index}', index=index, gap=frozen_gap)
            self.insert_check_items(profile, index, obj=obj, report=report, trace_floor={},
                                    composition_gaps=['group_key_missing'])
        _, book = self.read_check_items_artifacts(self.finish_check_items())
        first, second = list(book['逐份结论'].values)[1:]
        self.assertEqual(first[1], '未完成')
        self.assertNotIn('分组号', first[2])
        self.assertIn('需人工', second[1])
        self.assertIn('分组号', second[2])

    def test_check_items_counts_table_preallocated_unstarted_child_as_one_missing(self):
        from app.services import workflow_v2_iteration_store as store

        profile = self.set_check_items_version(count=2)
        obj, report = self.table_check_report()
        self.insert_check_items(profile, 0, obj=obj, report=report)
        unstarted, _ = self.table_check_report('合成启动失败', index=1)
        with get_conn() as conn:
            store.insert_table(conn, self.parent, 1, unstarted, profile=profile, iteration_node_id='review')
            row = store.items(conn, self.parent)[1]
            store.update_table(conn, row, status='failed', retry=True, error_code='workflow_skill_unavailable',
                               result={'child_run': dict(run_id=str(uuid4()), skill_id=self.skill,
                                                         skill_version_id=self.child_version, status='running')})
        _, book = self.read_check_items_artifacts(self.finish_check_items())
        self.assertEqual(list(book['按方面汇总'].values)[1][1:3], (1, 1))
        self.assertEqual(list(book['逐份结论'].values)[2][1], '未完成')

    def test_check_items_child_continue_between_rendering_and_publish(self):
        from app.services.report_blueprint_batch import word
        profile = self.set_check_items_version(records=True)
        child_id = self.insert_check_items(profile, 0, report=self.record_check_report(0))
        self.make_record_binding(0, child_id)
        self.request()

        def continued(*args, **kwargs):
            data = word(*args, **kwargs)
            self.update("UPDATE general_runs SET status='queued',ended_at=NULL WHERE run_id=%s", (child_id,))
            return data

        with patch('app.services.report_blueprint_batch.word', side_effect=continued):
            reports.run_report(self.parent, self.enqueue.await_args.args[1])
        stale = self.get()
        self.assertIn(stale['failure_code'], ('batch_report_stale', 'batch_report_children_running'))
        self.assertIsNone(stale['docx_path'])
        self.assertIsNone(stale['xlsx_path'])
        with get_conn() as conn:
            row = fetch_one(conn, 'SELECT output_artifacts_json FROM general_runs WHERE run_id=%s', (self.parent,))
            self.assertFalse(json.loads(row['output_artifacts_json'] or '[]'))
        self.update("UPDATE general_runs SET status='success',ended_at=%s WHERE run_id=%s", (utc_now_iso(), child_id))
        self.finish_check_items()

    def test_default_blueprint_ignores_empty_and_custom_legacy_requirements(self):
        from app.schemas.report_blueprint import blueprint_hash, default_blueprint
        for requirement in ('', '旧汇总要求'):
            self.set_check_items_version(count=0, requirement=requirement)
            with get_conn() as conn:
                parent, schema, profile = reports._parent(conn, self.parent, user_id=self.owner, role='member')
                blueprint, _, _ = reports._blueprint_snapshot(conn, parent, schema, profile, user_id=self.owner, role='member')
            self.assertEqual(blueprint_hash(blueprint), blueprint_hash(default_blueprint()))

    def test_enqueue_failure_is_isolated_and_retryable(self):
        self.enqueue.side_effect = RuntimeError('offline queue')
        self.assertEqual(self.request()['failure_code'], 'enqueue_failed')
        with get_conn() as conn:
            self.assertEqual(fetch_one(conn, 'SELECT status FROM general_runs WHERE run_id=%s', (self.parent,))['status'], 'success')

    def test_late_enqueue_failure_cannot_override_a_newer_request(self):
        async def late_failure(*args):
            self.update('UPDATE batch_reports SET started_at=%s WHERE parent_run_id=%s', (utc_now_iso(), self.parent))
            raise RuntimeError('synthetic late enqueue failure')

        self.enqueue.side_effect = late_failure
        self.assertEqual(self.request()['status'], 'pending')
        self.assertIsNone(self.get()['failure_code'])

    def test_worker_saves_both_artifacts_owner_scope_and_logical_hash_changes(self):
        profile = self.set_check_items_version()
        obj, ledger = self.table_check_report()
        self.insert_check_items(profile, 0, obj=obj, report=ledger)
        first = self.finish_check_items()
        self.assertEqual(first['row_count'], 1)
        self.assertTrue(first['docx_path'].startswith('exports/batch-'))
        self.assertTrue(first['xlsx_path'].endswith('.xlsx'))
        second = self.finish_check_items()
        self.assertEqual(second['snapshot_hash'], first['snapshot_hash'])
        self.update('UPDATE workflow_v2_iteration_items SET result_json=NULL WHERE parent_run_id=%s', (self.parent,))
        third = self.finish_check_items()
        self.assertNotEqual(third['snapshot_hash'], first['snapshot_hash'])

    def test_optional_analysis_projection_failure_still_commits_both_report_artifacts(self):
        self.set_check_items_version(count=0, analysis=True)
        with patch('app.services.report_blueprint_analysis.analysis_input', side_effect=RuntimeError('PRIVATE_MATERIAL')), \
             patch('app.services.general_task_service._call_llm_with_tools') as model:
            self.request()
            reports.run_report(self.parent)
            model.assert_not_called()
        result = self.get()
        self.assertEqual(result['status'], 'done', result)
        self.assertTrue(result['docx_path'].endswith('.docx'))
        self.assertTrue(result['xlsx_path'].endswith('.xlsx'))
        self.assertIn('分析未生成', result['reason'])
        self.assertNotIn('PRIVATE_MATERIAL', str(result))

    def test_delivery_coverage_is_consistent_in_word_excel_and_page(self):
        profile = self.set_check_items_version(count=1)
        obj, report = self.table_check_report(gap=True)
        self.insert_check_items(profile, 0, obj=obj, report=report)
        saved = self.finish_check_items()
        doc, book = self.read_check_items_artifacts(saved)
        self.assertIn('原表行缺少分组号', word_text(doc))
        self.assertIn('原表行缺少分组号', str(list(book['逐份结论'].values)))
        self.assertIn('未完成 1 份', saved['delivery_scope']['check'])

    def test_record_report_download_rechecks_record_source_permissions(self):
        self.update('UPDATE general_runs SET inputs_json=%s WHERE run_id=%s',
                    (json.dumps({'_batch_check': {'kind': 'encounter_batch_v1'}}), self.parent))
        with patch('app.services.batch_check_service.batch_parent_access', return_value=(True, None)), \
             patch('app.services.batch_check_service.batch_read_access', return_value=(True, 'revoked')) as access, get_conn() as conn:
            with self.assertRaisesRegex(ValueError, 'ARTIFACT_ACCESS_DENIED'):
                resolve_accessible_artifact_path(conn, run_id=self.parent, artifact_path='exports/batch-snapshot.docx', user_id=self.owner, role='member')
            access.assert_called_once_with(conn, self.parent, self.owner)

    def test_one_dropped_connection_while_reading_is_retried(self):
        import psycopg
        original = reports._blueprint_snapshot
        dropped = [psycopg.OperationalError('server closed the connection unexpectedly')]
        def read(*args, **kwargs):
            if dropped:
                raise dropped.pop()
            return original(*args, **kwargs)
        with patch.object(reports, '_blueprint_snapshot', side_effect=read), patch.object(reports.time, 'sleep') as pause:
            self.request()
            reports.run_report(self.parent)
        self.assertEqual(self.get()['status'], 'done')
        pause.assert_called_once_with(5)
        with patch.object(reports, '_blueprint_snapshot', side_effect=psycopg.OperationalError('down')), patch.object(reports.time, 'sleep'):
            self.request()
            reports.run_report(self.parent)
        self.assertEqual(self.get()['status'], 'failed')

    def test_worker_failure_does_not_change_batch_status(self):
        self.request()
        with patch('app.services.report_blueprint_batch.word', side_effect=TimeoutError):
            reports.run_report(self.parent)
        self.assertEqual(self.get()['status'], 'failed')
        with get_conn() as conn:
            self.assertEqual(fetch_one(conn, 'SELECT status FROM general_runs WHERE run_id=%s', (self.parent,))['status'], 'success')

    def test_delivery_scope_is_visible_only_for_the_same_snapshot_and_request(self):
        self.finish_check_items()
        self.assertIn('delivery_scope', self.get())
        self.request()
        self.assertNotIn('delivery_scope', self.get())

    def test_report_task_name_reaches_model_resolver_without_an_override(self):
        from tempfile import TemporaryDirectory
        from tests.unit.test_general_task_model_route import _settings
        from app.services.general_task_service import _call_llm_with_tools
        class Resolved(Exception):
            pass
        with TemporaryDirectory() as directory, \
             patch('app.services.general_task_service.get_settings', return_value=_settings(directory)), \
             patch('app.llm.registry_runtime.resolve_chat_completion_target', side_effect=Resolved) as resolver:
            with self.assertRaises(Resolved):
                _call_llm_with_tools([], [], task_name='generate_report')
        self.assertEqual(resolver.call_args.kwargs['task_name'], 'generate_report')
        self.assertEqual(resolver.call_args.kwargs['model_override'], '')

    def test_optional_analysis_uses_report_route_once_without_tools(self):
        self.set_check_items_version(count=0, analysis=True)
        response = dict(content='{"sentences":[{"text":"建议复核。","group":""}]}', model_name='stub')
        with patch('app.services.general_task_service._call_llm_with_tools', return_value=response) as model, \
             patch('app.services.sandbox_backend_adapter.create_sandbox_session') as sandbox:
            self.request()
            reports.run_report(self.parent)
            model.assert_called_once()
            sandbox.assert_not_called()
        self.assertEqual(model.call_args.args[1], [])
        self.assertEqual(model.call_args.kwargs['task_name'], 'generate_report')
        self.assertTrue(model.call_args.kwargs['single_attempt'])
        self.assertEqual(model.call_args.kwargs['source_context']['source_id'], self.parent)
        doc, _ = self.read_check_items_artifacts(self.get())
        self.assertIn('建议复核。', word_text(doc))

    def test_missing_optional_analysis_response_does_not_retry_or_block_the_files(self):
        self.set_check_items_version(count=0, analysis=True)
        with patch('app.services.general_task_service._call_llm_with_tools', return_value={}) as model:
            self.request()
            reports.run_report(self.parent)
            model.assert_called_once()
        result = self.get()
        self.assertEqual(result['status'], 'done')
        self.assertTrue(result['docx_path'] and result['xlsx_path'])
        self.assertIn('分析未生成', result['reason'])

    def test_tool_request_from_optional_analysis_cannot_execute_or_retry(self):
        self.set_check_items_version(count=0, analysis=True)
        response = dict(tool_calls=[dict(function=dict(name='run_python', arguments='{}'))])
        with patch('app.services.general_task_service._call_llm_with_tools', return_value=response) as model, \
             patch('app.services.sandbox_backend_adapter.create_sandbox_session') as sandbox:
            self.request()
            reports.run_report(self.parent)
            model.assert_called_once()
            sandbox.assert_not_called()
        self.assertIn('分析未生成', self.get()['reason'])

    def test_automatic_delivery_uses_no_model_even_with_an_analysis_section(self):
        self.set_check_items_version(count=0, analysis=True)
        with patch('app.services.general_task_service._call_llm_with_tools') as model:
            self.request(trigger='auto')
            reports.run_report(self.parent)
            model.assert_not_called()
        result = self.get()
        self.assertEqual(result['status'], 'done')
        self.assertTrue(result['docx_path'] and result['xlsx_path'])

    def batch_report_client(self):
        from app.api.v1.skill_runs import router
        from app.api.deps import get_current_user, get_db
        from app.schemas.auth import CurrentUser
        app = FastAPI(); app.include_router(router)
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(user_id=self.owner, role='member', display_name='owner', auth_method='test')
        def db():
            with get_conn() as conn:
                yield conn
        app.dependency_overrides[get_db] = db
        return TestClient(app)

    def test_get_and_post_routes(self):
        client = self.batch_report_client()
        self.assertEqual(client.get(f'/skill-runs/{self.parent}/batch-report').status_code, 200)
        response = client.post(f'/skill-runs/{self.parent}/batch-report')
        self.assertEqual(response.status_code, 200, response.text)
        client.post(f'/skill-runs/{self.parent}/batch-report'); self.assertEqual(self.enqueue.await_count, 1)

    def test_report_route_explains_unreadable_record_without_changing_export_permissions(self):
        from app.services import batch_check_service as record_batches

        read_access = record_batches.batch_read_access
        profile = self.set_check_items_version(records=True, count=1)
        self.insert_check_items(profile, 0)
        client = self.batch_report_client()
        url = f'/skill-runs/{self.parent}/batch-report'
        with patch.object(record_batches, 'batch_read_access', read_access), \
                patch.object(record_batches, 'record_result_access', return_value=(False, None)):
            response = client.get(url)
            self.assertEqual(response.status_code, 403)
            self.assertEqual(response.json()['detail'], 'batch_report_records_unavailable')
            self.assertEqual(client.post(url).status_code, 403)
        self.enqueue.assert_not_awaited()

    def test_frozen_table_excel_routes_deliver_identical_ledger(self):
        from openpyxl import load_workbook

        profile = self.set_check_items_version()
        self.update("UPDATE general_runs SET inputs_json=(inputs_json::jsonb || %s::jsonb)::text WHERE run_id=%s",
                    (json.dumps({'_table_review': {'kind': profile, 'inputs': {'file': 'fixture'}, 'item_count': 1,
                                                   'batch_execution_settings': {'group_mode': 'row'}}}), self.parent))
        obj, report = self.table_check_report()
        self.insert_check_items(profile, 0, obj=obj, report=report)
        client = self.batch_report_client()
        snapshots = []
        for route in ('table-review/export', 'result-view/export'):
            response = client.get(f'/skill-runs/{self.parent}/{route}')
            self.assertEqual(response.status_code, 200)
            with BytesIO(response.content) as stream:
                book = load_workbook(stream, read_only=True)
                snapshots.append([(sheet.title, list(sheet.values)) for sheet in book])
                book.close()
        self.assertEqual(snapshots[0], snapshots[1])
        filtered = client.get(f'/skill-runs/{self.parent}/result-view/export', params={'display_bucket': 'running'})
        self.assertEqual(filtered.status_code, 200)
        with BytesIO(filtered.content) as stream:
            book = load_workbook(stream, read_only=True)
            try:
                state = next(sheet for sheet in book if '逐份' in sheet.title)
                self.assertEqual(len(list(state.values)), 1)
            finally:
                book.close()
