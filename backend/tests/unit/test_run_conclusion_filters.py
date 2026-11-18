import sqlite3
import re
from unittest import TestCase
from unittest.mock import patch


class ConclusionFilters(TestCase):
    def test_saved_conclusions_map_to_a_few_categories_without_false_all_clear(self):
        from app.services.run_conclusion_filters import category_sql
        cases = {
            '发现问题': '有问题', '有问题': '有问题', '不合理': '有问题',
            '不适宜处方': '有问题', '超常处方': '有问题',
            '发现问题，另有10项未完成': '有问题',
            '需人工核对': '需人工', '待人工判断': '需人工',
            '合理': '未见问题', '未见问题': '未见问题', '未发现问题': '未见问题',
            '没查成': '未完成', '部分未完成': '未完成', '批量结果': '批量',
            '完成': '其他结论', '无对象': '其他结论', '部分合理': '其他结论',
            '作者自己的结论': '其他结论',
        }
        with sqlite3.connect(':memory:') as conn:
            conn.create_function('regexp_like', 2, lambda value, pattern: bool(re.search(pattern, value or '')))
            for value, expected in cases.items():
                with self.subTest(value=value):
                    row = conn.execute('SELECT ' + category_sql('c').replace('%%', '%') + ' FROM (SELECT ? AS c)', (value,)).fetchone()
                    self.assertEqual(row[0], expected)
            samples = "WITH samples(c) AS (VALUES ('未见问题'),('合理'),('有问题')) "
            raw = conn.execute(samples + 'SELECT c FROM samples WHERE c=?', ('未见问题',)).fetchall()
            grouped = conn.execute(samples + 'SELECT c FROM samples WHERE ' + category_sql('c') + '=?', ('未见问题',)).fetchall()
            self.assertEqual(raw, [('未见问题',)])
            self.assertEqual(grouped, [('未见问题',), ('合理',)])

    def test_category_filters_apply_before_paging_and_old_raw_links_still_work(self):
        from app.services import skill_run_router_service as runs
        with patch('app.services.patient_record_run_access.bound_run_read_where', return_value=('FALSE', [])):
            args = dict(user_id='u', role='admin', department=None)
            where, params = runs._run_list_where(None, conclusion='category:issue', **args)
            self.assertIn(runs.RUN_CONCLUSION_CATEGORY_SQL, where)
            self.assertEqual(params[-1], '有问题')
            where, params = runs._run_list_where(None, conclusion='合理', **args)
            self.assertNotIn(runs.RUN_CONCLUSION_CATEGORY_SQL, where)
            self.assertIn(runs.RUN_CONCLUSION_SQL, where)
            self.assertEqual(params[-1], '合理')
            where, params = runs._run_list_where(None, conclusion='未见问题', **args)
            self.assertNotIn(runs.RUN_CONCLUSION_CATEGORY_SQL, where)
            self.assertEqual(params[-1], '未见问题')
