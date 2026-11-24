from tests.support import test_env  # noqa: F401

from io import BytesIO
import json
import unittest
import uuid
from unittest.mock import patch

from openpyxl import load_workbook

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
        results = [arranged('不适宜处方', '剂量：40mg 超量'), arranged('合理', ''),
                   arranged(None, '缺体重', state='manual_required', reasons=['按记录或规则需人工判断']), None]
        with get_conn() as conn:
            execute(conn, '''INSERT INTO skills(skill_id, skill_name, skill_code, skill_category, applicable_review_type, status,
                created_at, updated_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''',
                (self.skill_id, 's', 's_' + self.skill_id[:8], 'drug', 'general', 'published', now, now))
            # The batch wrapper freezes the reviewer version every object runs on.
            execute(conn, '''INSERT INTO skill_versions(skill_version_id, skill_id, version_label, created_at)
                VALUES (%s,%s,%s,%s)''', (self.reviewer, self.skill_id, 'reviewer', now))
            execute(conn, '''INSERT INTO skill_versions(skill_version_id, skill_id, version_label, compiled_dsl_json, created_at)
                VALUES (%s,%s,%s,%s,%s)''', (self.wrapper, self.skill_id, 'batch', json.dumps(dict(frozen_dependencies=dict(
                    skills=dict(judge=dict(skill_id=self.skill_id, skill_version_id=self.reviewer))))), now))
            execute(conn, '''INSERT INTO general_runs(run_id, skill_id, skill_version_id, user_id, input_text, status, created_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s)''', (self.parent, self.skill_id, self.wrapper, 'u1', '', 'running', now))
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
        self.assertIn('按记录或规则需人工判断', note)
        coverage = '没有可核验的逐项检查结果，覆盖范围待核对'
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
        with get_conn() as conn:
            execute(conn, "UPDATE general_runs SET status='success' WHERE run_id=%s", (self.parent,))
            self.migrate(conn)
            mine = views.run_view(conn, self.children[0], user_id='u1', role='reviewer')
            legacy = views.run_view(conn, self.parent, user_id='u1', role='reviewer')
            with self.assertRaises(views.ResultViewError) as denied:
                views.run_view(conn, self.children[0], user_id='someone', role='reviewer')
        self.assertEqual((mine['source'], mine['editable'], mine['conclusion']['display']), ('author', True, '不适宜处方'))
        self.assertEqual(mine['fields'][0]['sources'], ['B1'])
        self.assertEqual(legacy['source'], 'legacy')
        self.assertEqual(denied.exception.status, 403)


if __name__ == '__main__':
    unittest.main()
