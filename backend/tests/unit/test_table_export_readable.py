"""Readable generic Excel contract; synthetic data, no model calls."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from io import BytesIO
import json
import unittest

from openpyxl import load_workbook
from app.services.batch_check_export_service import EXCEL_CELL_LIMIT, TRUNCATED_NOTE
from app.services.evidence_floor_service import REASONS
from app.services.table_review_export_service import workbook_bytes


def projection():
    return {'kind': 'user_table_review/v1', 'counts': {'total': 1, '需人工': 1}, 'items': [{
        'item_index': 0, 'group_key': '0001', 'row_indices': [2, 4], 'status': '需人工',
        'rows': [{'row': 2, 'fields': {'用户字段甲': '原值甲', '用户字段乙': '80mg'}},
                 {'row': 4, 'fields': {'用户字段甲': '原值乙', '用户字段乙': ''}}],
        'result': {'verdict': '需人工', 'findings': [{
            'check_label': '用户检查', 'verdict': '需人工', 'reason': '需要补查',
            'basis': [{'kind': 'kb', 'document_name': '合成资料.pdf', 'page_no': 3, 'quote': '资料原文'},
                      {'kind': 'record', 'row': 2, 'column_name': '用户字段乙', 'value': '80mg', 'quote': '80'}],
            'gap_reasons': ['source_text_required', 'citation_rejected'],
            'rejected_citations': [{'document_name': '未返回资料', 'page_no': 9,
                                    'reason': 'child_visible_citation_rejected'}],
            '用户附加列': '=1+1'}]},
        'tool_calls': [
            {'tool': 'search_skill_kb', 'query': '查询甲', 'returned_hits': [
                {'doc_title': '合成资料.pdf', 'page_no': 3, 'text': '原文' * 20000},
                {'doc_title': '资料乙', 'page_no': 7}]},
            {'tool': 'search_skill_kb', 'args': {'query': '查询乙'},
             'result_preview': json.dumps({'results': [{'doc_title': '资料丙', 'page_no': 2}], 'total': 1})}],
        'child_run': {'run_id': 'child-id', 'skill_version_id': 'version-id'}, 'error_code': None}]}


class ReadableWorkbookTests(unittest.TestCase):
    def book(self, data=None):
        book = load_workbook(BytesIO(workbook_bytes(data or projection())))
        self.addCleanup(book.close)
        return book

    def test_object_identity_summary_and_result(self):
        sheet = self.book()['逐对象']
        headers = [c.value for c in sheet[1]]
        row = dict(zip(headers, [c.value for c in sheet[2]]))
        self.assertEqual(row['对象内容'], '第2行\n用户字段甲：原值甲\n用户字段乙：80mg\n第4行\n用户字段甲：原值乙\n用户字段乙：')
        self.assertEqual(row['原行'], '2、4')
        self.assertEqual(row['总体结论'], '需人工')
        self.assertEqual(row['结论条数'], 1)
        self.assertIn(REASONS['source_text_required'], row['需人工原因'])
        self.assertEqual(row['子运行'], 'child-id')
        self.assertGreater(headers.index('子运行'), headers.index('结论条数'))

    def test_chinese_finding_columns_and_readable_basis(self):
        sheet = self.book()['结论明细']
        self.assertEqual([c.value for c in sheet[1]][:8],
                         ['对象序号', '检查项', '结论', '理由', '依据', '依据核对', '需人工原因', '被拒引用'])
        self.assertEqual(sheet['E2'].value, '《合成资料.pdf》第3页：资料原文\n第2行 用户字段乙：80mg')
        self.assertIn('已核对资料原文', sheet['F2'].value)
        self.assertIn('已核对对象原文', sheet['F2'].value)
        self.assertEqual(sheet['G2'].value, '\n'.join(REASONS[k] for k in ['source_text_required', 'citation_rejected']))
        self.assertIn('《未返回资料》第9页', sheet['H2'].value)
        self.assertNotIn('child_visible_citation_rejected', sheet['H2'].value)
        self.assertEqual(sheet['I2'].value, "'=1+1")
        self.assertEqual(sheet['I2'].data_type, 's')

    def test_tool_calls_expand_without_raw_json_or_truncation(self):
        book = self.book()
        sheet = book['工具与引用']
        self.assertEqual([c.value for c in sheet[1]], ['对象序号', '工具', '查询内容', '返回条数', '返回的资料标题与页码'])
        self.assertEqual(sheet.max_row, 3)
        self.assertEqual([c.value for c in sheet[2]], [1, '知识库检索', '查询甲', 2, '《合成资料.pdf》第3页\n《资料乙》第7页'])
        self.assertEqual([c.value for c in sheet[3]], [1, '知识库检索', '查询乙', 1, '《资料丙》第2页'])
        for tab in book:
            for row in tab:
                for cell in row:
                    self.assertNotIn(TRUNCATED_NOTE, str(cell.value))
                    self.assertNotEqual(cell.data_type, 'f')

    def test_truncated_tool_preview_is_not_an_exact_return_count(self):
        data = projection()
        data['items'][0]['tool_calls'] = [{'tool': 'search_skill_kb', 'args': {'query': '历史查询'},
            'result_preview': '{"results": [{"doc_title": "资料甲", "page_no": 5, "content":'}]
        sheet = self.book(data)['工具与引用']
        self.assertEqual(sheet['D2'].value, '未完整记录')
        self.assertEqual(sheet['E2'].value, '《资料甲》第5页\n（仅显示已记录的资料，完整结果见运行详情）')

    def test_chinese_counts_missing_results_and_empty_tools(self):
        data = projection()
        data['counts'] = {'total': 3, '不合理': 1, '需人工': 1, '合理': 0, 'technical_failures': 1, 'pending': 0}
        failed = deepcopy(data['items'][0])
        failed.update(item_index=1, result=None, status='technical_failures', tool_calls=[], error_code='test_failure')
        data['items'].append(failed)
        book = self.book(data)
        self.assertEqual([book['统计'].cell(i, 1).value for i in range(2, 8)], ['总数', '不合理', '需人工', '合理', '失败', '待处理'])
        self.assertEqual(book['工具与引用'].max_row, 3)
        headers = [c.value for c in book['逐对象'][1]]
        row = dict(zip(headers, [c.value for c in book['逐对象'][3]]))
        self.assertEqual(row['状态'], '失败')
        self.assertIsNone(row['总体结论'])
        self.assertEqual(row['结论条数'], 0)

    def test_soft_truncation_keeps_marker(self):
        data = projection()
        data['items'][0]['result']['findings'][0]['reason'] = '长' * (EXCEL_CELL_LIMIT + 50)
        value = self.book(data)['结论明细']['D2'].value
        self.assertEqual(len(value), EXCEL_CELL_LIMIT)
        self.assertTrue(value.endswith(TRUNCATED_NOTE))

    def test_unknown_tool_and_missing_page_do_not_invent_metadata(self):
        data = projection()
        data['items'][0]['tool_calls'] = [
            {'tool': '用户工具', 'args': {'query': '=查询'}, 'result_preview': '{"results": [], "total": 0}'},
            {'tool': 'search_skill_kb', 'returned_hits': [{'doc_title': '页码缺失资料', 'page_no': None}]}]
        sheet = self.book(data)['工具与引用']
        self.assertEqual(sheet['B2'].value, '用户工具')
        self.assertEqual(sheet['C2'].value, "'=查询")
        self.assertEqual(sheet['D2'].value, 0)
        self.assertEqual(sheet['E3'].value, '《页码缺失资料》（页码未记录）')
