from tests.support import test_env  # noqa: F401

from hashlib import sha256
from io import BytesIO
import json
import unittest
import uuid
from unittest.mock import patch

from openpyxl import Workbook, load_workbook

from app.core.config import get_settings
from app.core.database import execute, get_conn, utc_now_iso
from app.services import author_result_edits as edits
from app.services import skill_result_view_service as views
from tests.support.pg_temp_schema import set_up_temp_pg_schema, tear_down_temp_pg_schema

SHAPE = dict(version=1, kind='row', conclusion=dict(label='点评结论', options=['合理', '不适宜处方']),
             fields=[dict(key='problems', label='存在问题', type='cited_text', options=[], multi=False, allow_empty=True)],
             sections=[], show='problems_only')


def arranged(conclusion, text, state='done', reasons=()):
    return dict(schema='author_result/v1', shape=SHAPE, state=state, reasons=list(reasons), conclusion=conclusion,
                values=dict(problems=text), sections={}, sources=dict(problems=['B1'] if text else []), unverified=[],
                refs=dict(B1=dict(source_kind='reference', document_name='指导原则.pdf', page_no=3, quote='奥美拉唑 20mg qd')))


class ResultViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        set_up_temp_pg_schema(cls, prefix='result_view')

    @classmethod
    def tearDownClass(cls):
        tear_down_temp_pg_schema(cls)

    def setUp(self):
        self.skill_id, self.parent = str(uuid.uuid4()), str(uuid.uuid4())
        self.wrapper, self.reviewer = str(uuid.uuid4()), str(uuid.uuid4())
        self.children = [str(uuid.uuid4()) for _ in range(4)]
        now = utc_now_iso()
        file_id = str(uuid.uuid4())
        storage_key = f'{file_id}.xlsx'
        workbook_path = get_settings().storage_root / storage_key
        workbook = Workbook()
        workbook.active.append(['对象'])
        for index in range(len(self.children)):
            workbook.active.append([f'k{index}'])
        workbook.save(workbook_path)
        self.addCleanup(workbook_path.unlink, missing_ok=True)
        original = workbook_path.read_bytes()
        table_review = dict(kind='user_table_review/v1', inputs=dict(file=file_id), item_count=len(self.children))
        results = [arranged('不适宜处方', '剂量：40mg 超量'), arranged('合理', ''),
                   arranged(None, '缺体重', state='manual_required', reasons=['按记录或规则需人工判断']), None]
        with get_conn() as conn:
            execute(conn, '''INSERT INTO users(user_id,username,password_hash,role,is_active,created_at,updated_at)
                VALUES ('u1','u1','fixture','member',TRUE,%s,%s) ON CONFLICT (user_id) DO NOTHING''', (now, now))
            execute(conn, '''INSERT INTO files(file_id,original_name,storage_key,file_sha256,file_size_bytes,
                owner_user_id,visibility_scope,lifecycle_status,created_at)
                VALUES (%s,'合成原表.xlsx',%s,%s,%s,'u1','user','active',%s)''',
                (file_id, storage_key, sha256(original).hexdigest(), len(original), now))
            execute(conn, '''INSERT INTO skills(skill_id, skill_name, skill_code, skill_category, applicable_review_type, status,
                created_at, updated_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''',
                (self.skill_id, 's', 's_' + self.skill_id[:8], 'drug', 'general', 'published', now, now))
            # The batch wrapper freezes the reviewer version every object runs on.
            execute(conn, '''INSERT INTO skill_versions(skill_version_id, skill_id, version_label, created_at)
                VALUES (%s,%s,%s,%s)''', (self.reviewer, self.skill_id, 'reviewer', now))
            execute(conn, '''INSERT INTO skill_versions(skill_version_id, skill_id, version_label, compiled_dsl_json, created_at)
                VALUES (%s,%s,%s,%s,%s)''', (self.wrapper, self.skill_id, 'batch', json.dumps(dict(frozen_dependencies=dict(
                    skills=dict(judge=dict(skill_id=self.skill_id, skill_version_id=self.reviewer))))), now))
            execute(conn, '''INSERT INTO general_runs(run_id, skill_id, skill_version_id, user_id, input_text, status,
                created_at, inputs_json) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''',
                (self.parent, self.skill_id, self.wrapper, 'u1', '', 'running', now,
                 json.dumps({'_table_review': table_review})))
            for index, (child, result) in enumerate(zip(self.children, results)):
                execute(conn, '''INSERT INTO general_runs(run_id, skill_id, skill_version_id, user_id, input_text, inputs_json,
                    options_json, status, created_at, parent_run_id, author_result_json) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
                    (child, self.skill_id, self.reviewer, 'u1', '', json.dumps({'input_text': f'审核对象：对象：k{index}'}),
                     json.dumps({'_table_object_binding': dict(item_key=f'k{index}', parent_run_id=self.parent)}),
                     'success' if result else 'running', now, self.parent, json.dumps(result, ensure_ascii=False) if result else None))
                execute(conn, '''INSERT INTO workflow_v2_iteration_items(parent_run_id, iteration_node_id, item_index, status,
                    created_at, updated_at, profile, item_key, frozen_input_json, result_json)
                    VALUES (%s,'review_objects',%s,%s,%s,%s,'user_table_review/v1',%s,%s,%s)''',
                    (self.parent, index, 'success' if result else 'running', now, now, f'k{index}',
                     json.dumps(dict(item_key=f'k{index}', group_key=f'处方{index + 1}', row_indices=[index + 2], rows=[])),
                     json.dumps(dict(result=dict(child_run_id=child)))))
            conn.commit()

    def test_batch_rows_count_filter_and_respect_edits(self):
        with get_conn() as conn:
            edits.record_edit(conn, run_id=self.children[2], user_id='u1', role='reviewer', path='conclusion',
                              value='合理', expected_revision=0, request_id=str(uuid.uuid4()))
            conn.commit()
            view = views.batch_view(conn, self.parent, user_id='u1', role='reviewer')
            only = views.batch_view(conn, self.parent, user_id='u1', role='reviewer', display='合理')
        self.assertEqual(view['counts'], {'problem': 0, 'manual': 3, 'running': 1, 'not_finished': 0, 'clear': 0})
        self.assertTrue(view['unfinished'])
        self.assertEqual([r['label'] for r in view['rows']], ['处方1', '处方2', '处方3', '处方4'])
        self.assertEqual(view['rows'][2]['view']['conclusion']['edit']['original'], '待人工判断')
        self.assertEqual([r['label'] for r in only['rows']], ['处方2', '处方3'])
        self.assertEqual(view['shape']['conclusion']['label'], '点评结论')

    def test_closed_batch_list_keeps_unfinished_child_visible(self):
        from app.services.skill_run_router_service import list_skill_runs

        params = dict(user_id='u1', role='admin', department=None, is_department_head=False,
            skill_id=self.skill_id, skill_version_id=self.wrapper)
        with get_conn() as conn:
            execute(conn, """UPDATE general_runs SET status='success', completion_state='coverage_unknown',
                completion_summary_json=%s WHERE run_id=%s""",
                (json.dumps(dict(state='coverage_unknown', label='结果已生成，覆盖范围待核对')), self.parent))
            result = list_skill_runs(conn, **params, completion='success_incomplete')
            self.assertEqual(result['total'], 1)
            row = result['items'][0]
            self.assertEqual(row['status'], 'success')
            self.assertEqual(row['result_completion']['state'], 'incomplete')
            self.assertEqual(row['result_completion']['label'], '还有内容未完成')
            self.assertEqual(list_skill_runs(conn, **params, completion='coverage_unknown')['total'], 0)
            execute(conn, "UPDATE general_runs SET status='success', completion_state='incomplete' WHERE run_id=%s", (self.children[3],))
            self.assertEqual(list_skill_runs(conn, **params, completion='success_incomplete')['total'], 1)
            execute(conn, "UPDATE general_runs SET status='success', completion_state='complete' WHERE run_id=%s", (self.children[3],))
            self.assertEqual(list_skill_runs(conn, **params, completion='success_incomplete')['total'], 0)

    def migrate(self, conn):
        """The skill gets a published version with a confirmed shape; its unshaped results become history."""
        execute(conn, '''INSERT INTO skill_versions(skill_version_id, skill_id, version_label, is_published, output_schema_json, created_at)
            VALUES (%s,%s,%s,1,%s,%s)''', (str(uuid.uuid4()), self.skill_id, 'shaped',
            json.dumps({'author_shape': {'kind': 'row'}}), utc_now_iso()))

    def test_detail_carries_the_same_explicit_history_identity_as_result_view(self):
        from app.services.skill_run_router_service import get_skill_run_detail
        child = self.children[0]
        with get_conn() as conn, patch('app.services.skill_run_router_service._ensure_general_engine_enabled'):
            execute(conn, 'UPDATE general_runs SET author_result_json=NULL,output=%s WHERE run_id=%s', ('保存的原始输出', child))
            # Still published without a shape: its own results keep showing, never as history.
            self.assertIsNone(views.run_view(conn, child, user_id='u1', role='reviewer')['source'])
            self.migrate(conn)
            for status, source in [('success', 'legacy'), ('running', None), ('failed', None)]:
                execute(conn, 'UPDATE general_runs SET author_result_json=NULL,status=%s,output=%s WHERE run_id=%s',
                        (status, '保存的原始输出', child))
                detail = get_skill_run_detail(conn, child, user_id='u1', role='reviewer', department=None, is_department_head=False)
                view = views.run_view(conn, child, user_id='u1', role='reviewer')
                self.assertEqual(detail['result_view_source'], source)
                self.assertEqual(detail['result_view_source'], view['source'])
                self.assertEqual(detail['analysis_result']['output'], None if status == 'failed' else '保存的原始输出')
                if status == 'failed':
                    self.assertTrue(detail['answer_notice'])
            failed_shape = dict(arranged(None, '', state='not_checked', reasons=['整理失败']), organized=False)
            execute(conn, 'UPDATE general_runs SET status=%s,author_result_json=%s WHERE run_id=%s',
                    ('success', json.dumps(failed_shape), child))
            detail = get_skill_run_detail(conn, child, user_id='u1', role='reviewer', department=None, is_department_head=False)
            self.assertEqual(detail['result_view_source'], 'author')
            self.assertFalse(detail['result_view']['organized'])

    def test_member_run_endpoint_explains_skipped_attachments_without_technical_text(self):
        from types import SimpleNamespace
        from app.api.v1.skill_runs import get_skill_run_endpoint

        uploaded, bound = [str(uuid.uuid4()) for _ in range(2)]
        warnings = [f'runtime_file_skipped:{uploaded}(合成错误 /private/cache)',
                    f'bound_file_skipped:{bound}(合成读取失败)',
                    'item_split_failed', 'invalid_output_artifact_skipped:/private/result.xlsx(missing)']
        child = self.children[0]
        with get_conn() as conn, patch('app.services.skill_run_router_service._ensure_general_engine_enabled'):
            execute(conn, '''UPDATE general_runs SET warnings_json=%s,input_files_json=%s,bound_files_snapshot_json=%s
                WHERE run_id=%s''', (json.dumps(warnings), json.dumps([uploaded]),
                    json.dumps([dict(file_id=bound, original_name='合成私人资料.pdf')]), child))
            def detail(role):
                return json.loads(get_skill_run_endpoint(child, conn=conn, current_user=SimpleNamespace(
                    user_id='u1', role=role, department=None, is_department_head=False)).body)['data']

            member, admin = detail('member'), detail('admin')
        expected = ['有一份附件未能读取，请检查后重新上传。',
                    '条目识别没完成，已按原行继续检查。', '有一份生成文件未能交付，请检查结果或重新运行。']
        for response in (member, admin):
            self.assertEqual(response['reader_warnings'], expected)
            self.assertEqual(set(response['result_view']['warning_messages']), set(expected))
            self.assertEqual([item['text'] for item in response['result_view']['attention']].count(expected[0]), 1)
        self.assertNotRegex(str(member['warnings']), 'skipped|/private|未能说明具体原因|合成私人资料')
        self.assertNotIn('attention_technical', member['result_view'])
        self.assertEqual(admin['warnings'], warnings)
        self.assertEqual(admin['result_view']['attention_technical'], warnings)

    def test_member_run_endpoint_explains_document_report_autofill_failure_like_assembly_failure(self):
        from types import SimpleNamespace
        from app.api.v1.skill_runs import get_skill_run_endpoint

        child = self.children[3]
        with get_conn() as conn, patch('app.services.skill_run_router_service._ensure_general_engine_enabled'):
            for warning in ('tool_runtime_document_report_assemble_failed', 'document_report_autofill_failed'):
                with self.subTest(warning=warning):
                    execute(conn, 'UPDATE general_runs SET warnings_json=%s WHERE run_id=%s', (json.dumps([warning]), child))
                    member = json.loads(get_skill_run_endpoint(child, conn=conn, current_user=SimpleNamespace(
                        user_id='u1', role='member', department=None, is_department_head=False)).body)['data']
                    self.assertEqual(member['warnings'], ['文档报告没能整理完成，请查看保留的内容或重新运行。'])

    def test_export_uses_author_columns_and_edited_values(self):
        with get_conn() as conn:
            edits.record_edit(conn, run_id=self.children[0], user_id='u1', role='reviewer', path='values.problems',
                              value='剂量：40mg 超过说明书', expected_revision=0, request_id=str(uuid.uuid4()))
            conn.commit()
            rows, shape = views.batch_rows(conn, self.parent, user_id='u1', role='reviewer')
        sheet = load_workbook(BytesIO(views.author_rows_xlsx(shape, rows))).active
        values = [[c.value for c in row] for row in sheet.iter_rows()]
        self.assertEqual(values[0], ['对象', '点评结论', '存在问题', '说明', '出处', '人工修改', '检查完成情况', '结果分类'])
        self.assertEqual([r[-1] for r in values[1:]], [views.BUCKET_LABELS[views.row_bucket(r)] for r in rows])
        self.assertEqual(values[1][:3], ['处方1', '不适宜处方', '剂量：40mg 超过说明书'])
        self.assertIn('指导原则.pdf第3页', values[1][4])
        self.assertEqual(values[1][5], '存在问题')
        self.assertEqual(values[3][1:3], ['待人工判断', '缺体重'])
        # The page and Excel now retain coverage alongside the manual reason.
        note = views.attention_explanation(rows[2]['view'], include_coverage=False)
        self.assertEqual(values[3][3], note)
        self.assertIn('请结合原文核对这项判断。', note)
        # 第五批 B 包把覆盖缺口改成药师能懂的短句；覆盖原因仍只在覆盖列、不混入人工原因。
        coverage = '没有可核对的逐项结果'
        self.assertIn(coverage, values[3][6])
        self.assertNotIn(coverage, note)
        self.assertIn('需要人工核对的问题', note)
        self.assertEqual(values[4][1], '运行中')

    def test_platform_state_wins_display_counts_and_export(self):
        unverified = arranged('合理', '无出处的说法', state='manual_required', reasons=['有内容的出处没有对上本次已核对的依据'])
        with get_conn() as conn:
            execute(conn, 'UPDATE general_runs SET author_result_json=%s WHERE run_id=%s',
                    (json.dumps(unverified, ensure_ascii=False), self.children[1]))
            conn.commit()
            view = views.batch_view(conn, self.parent, user_id='u1', role='reviewer')
            single = views.run_view(conn, self.children[1], user_id='u1', role='reviewer')
        self.assertEqual(view['counts'], {'problem': 0, 'manual': 3, 'running': 1, 'not_finished': 0, 'clear': 0})
        # Only objects already counted under "manual" can be split off as manual conclusions.
        self.assertEqual(view['completion_counts']['manual_conclusion'], 0)
        self.assertEqual((single['conclusion']['display'], single['conclusion']['value']), ('待人工判断', '合理'))

    def test_a_row_never_shows_another_objects_child(self):
        # Another object's child; this object's key only mentioned in the input text; another skill version.
        tampers = [('UPDATE workflow_v2_iteration_items SET result_json=%s WHERE parent_run_id=%s AND item_index=0',
                    (json.dumps(dict(result=dict(child_run_id=self.children[1]))), self.parent)),
                   ('UPDATE general_runs SET options_json=%s, inputs_json=%s WHERE run_id=%s',
                    (json.dumps({'_table_object_binding': dict(item_key='k9', parent_run_id=self.parent)}),
                     json.dumps({'input_text': '对象：k0'}), self.children[0])),
                   ('UPDATE general_runs SET skill_version_id=%s WHERE run_id=%s', (self.wrapper, self.children[0]))]
        for sql, params in tampers:
            with self.subTest(sql=sql[:40]), get_conn() as conn:
                execute(conn, sql, params)
                with self.assertRaises(views.ResultViewError) as caught:
                    views.batch_view(conn, self.parent, user_id='u1', role='reviewer')
                conn.rollback()
            self.assertEqual(caught.exception.code, 'batch_child_identity_invalid')

    def test_run_export_takes_batch_objects_only_as_the_batch_shows_them(self):
        from app.services import skill_run_router_service as router
        runs = [dict(run_id=child, parent_run_id=self.parent, created_at='2026-10-24T08:00:00', skill_version_id=self.reviewer,
                     version_label='v1', author_result_json=json.dumps(arranged('不适宜处方', '剂量：40mg 超量'), ensure_ascii=False))
                for child in self.children[:2]]
        stray = dict(runs[0], run_id=str(uuid.uuid4()))
        real = views.batch_rows

        def record_closed(conn, parent, **kwargs):  # the reader lost access to the second object's record
            rows, shape = real(conn, parent, **kwargs)
            rows[1] = dict(rows[1], view=None, label='病历不可查看', reasons=['病历不可查看'])
            return rows, shape
        with get_conn() as conn, patch.object(views, 'batch_rows', side_effect=record_closed):
            kept = router._batch_children_as_shown(conn, runs + [stray], user_id='u1', role='reviewer')
        self.assertEqual([r['run_id'] for r in kept], self.children[:2])
        sheet = load_workbook(BytesIO(views.author_runs_workbook(kept, {}))).active
        values = [[c.value for c in row] for row in sheet.iter_rows()]
        self.assertNotIn('结果分类', values[0], 'cross-run exports do not have the batch page classification')
        self.assertEqual(values[1][:3], ['2026-10-24 08:00 · 批量 · 处方1', '不适宜处方', '剂量：40mg 超量'])
        self.assertEqual(values[2][:4], ['2026-10-24 08:00 · 批量 · 病历不可查看', '不可查看', None, '病历不可查看'])

    def test_single_view_access_and_legacy_fallback(self):
        legacy_id = str(uuid.uuid4())
        with get_conn() as conn:
            execute(conn, '''INSERT INTO general_runs(run_id, skill_id, skill_version_id, user_id, input_text,
                status, created_at) VALUES (%s,%s,%s,'u1','','success',%s)''',
                (legacy_id, self.skill_id, self.reviewer, utc_now_iso()))
            self.migrate(conn)
            mine = views.run_view(conn, self.children[0], user_id='u1', role='reviewer')
            legacy = views.run_view(conn, legacy_id, user_id='u1', role='reviewer')
            with self.assertRaises(views.ResultViewError) as denied:
                views.run_view(conn, self.children[0], user_id='someone', role='reviewer')
        self.assertEqual((mine['source'], mine['editable'], mine['conclusion']['display']), ('author', True, '不适宜处方'))
        self.assertEqual(mine['fields'][0]['sources'], ['B1'])
        self.assertEqual(legacy['source'], 'legacy')
        self.assertEqual(denied.exception.status, 403)


class ReaderAttentionTests(unittest.TestCase):
    def test_saved_manual_reasons_project_to_one_specific_next_step(self):
        reasons = ['按记录或规则需人工判断', '查出的问题都需人工确认，结论待人工判断']
        view = dict(state='manual_required', reasons=reasons)
        self.assertEqual([item['text'] for item in views.attention_messages(view)], ['请逐条核对列出的问题。'])
        self.assertEqual(view['reasons'], reasons)

    def test_reader_citation_notice_preserves_a_check_prefix_and_punctuation(self):
        old = '部分引用未通过本次交付原文核对'
        new = '部分引用没能对照原文核实'
        for prefix, suffix in (('', ''), ('', '。'), ('给药途径：', '，需要复核。')):
            with self.subTest(prefix=prefix, suffix=suffix):
                self.assertEqual(views.attention_text(prefix + old + suffix), prefix + new + suffix)

    def test_floor_review_compacts_only_the_same_run_notes_and_keeps_item_identity(self):
        from app.services.evidence_floor_service import manual_review

        missing = '答案没有给出可核对的资料原文。'
        findings = [
            dict(conclusion='可定位的原句', gap_reasons=['answer_source_missing'], review_reasons=[missing]),
            dict(conclusion='不可公开的引用', gap_reasons=['citation_rejected'], review_reasons=['引用未通过核对。']),
        ]
        report = dict(schema_version='evidence_floor/v1', findings=findings, manual_review=manual_review(findings))
        exact_notes = [f"{item['label']}：{' '.join(item['reasons'])}" for item in report['manual_review']['items']]
        view = dict(notes=[*exact_notes, '补充资料冲突，请人工核对。'])
        shown = views.completion_view(view, report)
        self.assertEqual(shown['notes'], ['补充资料冲突，请人工核对。'])
        self.assertEqual(len(shown['evidence_review']), 2)
        self.assertEqual(shown['evidence_review'][0]['text'], '可定位的原句')
        self.assertEqual(shown['evidence_review'][1]['text'], '')
        self.assertIn('部分内容缺少可核对的资料原文。', [m['text'] for m in shown['attention']])
        missing_binding = views.completion_view(dict(notes=exact_notes[:1]), report)
        self.assertNotIn('evidence_review', missing_binding)
        self.assertEqual(missing_binding['notes'], exact_notes[:1])
        self.assertEqual(view['notes'][:2], exact_notes)

    def test_coverage_and_reference_are_independent_and_full_completion_gates_stop(self):
        from app.services.runtime_limits import stop_label

        stop = stop_label('tool_call_repeated')
        evidence = views.ATTENTION_WORDS['consistency_review_incomplete']
        for completion, hides_stop in (
                (dict(state='complete', coverage_known=True, pending=[]), True),
                (dict(state='complete', coverage_known=False, pending=[]), False),
                (dict(state='complete', coverage_known=True), False),
                (dict(state='incomplete', coverage_known=True, pending=[]), False)):
            result = views.attention_messages(dict(result_completion={**completion,
                'stop_reasons': [stop], 'runtime_limits': {'message': '一致性复核只查看了部分引用，尚未核对完整依据。'}}))
            self.assertEqual(sum(entry['text'] == evidence for entry in result), 1)
            self.assertEqual(any(entry['group'] == 'coverage' for entry in result), not hides_stop)
            self.assertFalse(any(stop in entry['text'] for entry in result))


    def test_reader_check_reasons_groups_only_unambiguous_matches(self):
        cause = '缺少本项规范资料原文依据'
        items = [
            dict(conclusion_code='manual_required', object_name='合成项目', check_label=label, review_reasons=[cause])
            for label in ('剂量', '途径', '频次', '频次', '疗程')
        ]
        entries = [dict(label=f'合成项目 · {label}', reason=cause) for label in ('剂量', '途径', '频次')]
        entries.append(dict(label='合成项目 · 疗程', reason='缺少用药时间'))
        result = views._reader_check_reasons({}, {'items':items}, {'manual':entries})
        self.assertEqual(result['check_review_groups'], {cause:['合成项目 · 剂量', '合成项目 · 途径']})
        result['result_completion'] = {'state':'complete', 'manual':entries}
        messages = views.attention_messages(result)
        self.assertIn('合成项目 · 频次：' + cause, [m['text'] for m in messages])
        self.assertIn('合成项目 · 疗程：缺少用药时间', [m['text'] for m in messages])

    def test_reader_attention_keeps_all_targets_when_reason_text_coalesces(self):
        messages = views.attention_messages({'check_review_groups': {
            '资料待核。':['合成检查甲'], '资料待核':['合成检查乙', '合成检查甲'],
        }})
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0]['targets'], ['合成检查甲', '合成检查乙'])

    def test_record_source_labels_verify_role_permission_and_frozen_bindings(self):
        from copy import deepcopy
        from fastapi import HTTPException
        from app.schemas.auth import CurrentUser
        from app.services import patient_record_access, patient_record_run_context, patient_record_snapshots

        actor = CurrentUser(user_id='reader', display_name='reader', role='admin', auth_method='debug')
        locator = dict(kind='snapshot_detail', version_id='record-v', parse_run_id='parse-v',
                       detail_id='detail-v', record_document_id='doc-v')
        source = dict(locator=locator, version_id='record-v', parse_run_id='parse-v')
        result = {'refs': {'R1': source, 'R2': deepcopy(source)}}
        directory = {'items': [dict(document_id='doc-v', document_type='医嘱单',
                                    detail_ids=['detail-v'], date_raw='2026-11-25')]}
        with patch.object(patient_record_run_context, 'load_user', return_value=actor) as load, \
                patch.object(patient_record_access, 'parse_binding', return_value=({'source_kind':'mda_medcase'}, {})) as read, \
                patch.object(patient_record_snapshots, 'snapshot_directory', return_value=directory) as snapshot:
            returned = views.with_record_source_labels(None, result, user_id='reader', role='member')
            self.assertEqual([(s['document_name'], s['source_date']) for s in returned['refs'].values()],
                             [('医嘱单', '2026-11-25')] * 2)
            self.assertNotIn('document_name', source)
            self.assertEqual(read.call_count, 1)
            self.assertEqual(snapshot.call_count, 1)
            self.assertEqual(read.call_args.args[1:4:2], ('record-v', 'parse-v'))
            self.assertFalse(read.call_args.args[2].is_admin)

            for location_key in ('version_id', 'parse_run_id', 'detail_id', 'record_document_id'):
                with self.subTest(location_key=location_key):
                    candidate = deepcopy(source)
                    candidate['locator'][location_key] = 'other'
                    self.assertEqual(views.with_record_source_labels(None, {'refs':{'R1':candidate}},
                        user_id='reader', role='member'), {'refs':{'R1':candidate}})

            snapshot.reset_mock()
            read.side_effect = HTTPException(404, 'PATIENT_RECORD_VERSION_NOT_FOUND')
            self.assertEqual(views.with_record_source_labels(None, result, user_id='reader', role='member'), result)
            snapshot.assert_not_called()
            read.side_effect = HTTPException(404, 'PATIENT_RECORD_PARSE_NOT_FOUND')
            self.assertEqual(views.with_record_source_labels(None, result, user_id='reader', role='member'), result)
            snapshot.assert_not_called()

            actor.role = 'member'
            read.reset_mock()
            self.assertEqual(views.with_record_source_labels(None, result, user_id='reader', role='admin'), result)
            read.assert_not_called()
            load.side_effect = HTTPException(403, 'PATIENT_RECORD_ACTOR_INACTIVE')
            self.assertEqual(views.with_record_source_labels(None, result, user_id='reader', role='member'), result)
            read.assert_not_called()


if __name__ == '__main__':
    unittest.main()
