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
        book = self.book()
        self.assertEqual(book.sheetnames[:2], ['点评结果', '逐对象汇总'])
        self.assertEqual(book['点评结果']['B2'].value, '0001')
        self.assertEqual(book['点评结果']['C2'].value, '2、4')
        self.assertEqual(book['逐对象汇总']['C2'].value, '需人工')
        self.assertEqual(book['逐对象汇总']['F2'].value, '已完成')
        self.assertEqual(book['逐对象汇总']['E2'].value, 1)
        self.assertEqual(book.sheetnames[-1], '技术明细')
        self.assertNotIn('结论明细', book.sheetnames)
        self.assertNotIn('工具与引用', book.sheetnames)

    def test_chinese_finding_columns_and_readable_basis(self):
        book = self.book(); sheet = book['点评结果']
        self.assertEqual([c.value for c in sheet[1]],
            ['序号','对象','原行','检查项','结论状态','结论','原因','建议动作','依据核对','缺口','药师审核','用户字段甲','用户字段乙'])
        self.assertIn('已核对资料原文', sheet['I2'].value)
        self.assertIn('已核对对象原文', sheet['I2'].value)
        self.assertEqual(sheet['J2'].value, '\n'.join(REASONS[k] for k in ['source_text_required','citation_rejected']))
        self.assertEqual(book['原文依据']['H2'].value, '资料原文')
        audit = '\n'.join(str(c.value) for row in book['技术明细'] for c in row)
        self.assertIn('未返回资料', audit)
        self.assertIn('用户附加列', audit)
        self.assertIn('child-id', audit)
        self.assertIn('version-id', audit)

    def test_source_columns_follow_in_original_order_for_grouping(self):
        data = projection()
        data['items'][0]['cell_refs'] = {'r1': {'field': '用户字段乙', 'coordinate': 'B2'},
                                         'r2': {'field': '用户字段甲', 'coordinate': 'C2'},
                                         'r3': {'field': '序号', 'coordinate': 'A2'}}
        data['items'][0]['rows'][0]['fields']['序号'] = '7'
        book = self.book(data)
        overview = [c.value for c in book['逐对象汇总'][1]]
        self.assertEqual(overview[7:], ['原表序号', '用户字段乙', '用户字段甲'])
        self.assertEqual([c.value for c in book['逐对象汇总'][2]][7:], ['7', '80mg', '原值甲；原值乙'])
        self.assertEqual([c.value for c in book['点评结果'][2]][11:], ['7', '80mg', '原值甲；原值乙'])

    def test_audit_preserved_without_formula_execution_or_truncation(self):
        book = self.book()
        audit = '\n'.join(str(c.value) for row in book['技术明细'] for c in row)
        self.assertIn('查询甲', audit); self.assertIn('查询乙', audit)
        self.assertIn('原文' * 14000, audit)
        for tab in book:
            for row in tab:
                for cell in row:
                    self.assertNotEqual(cell.data_type, 'f')

    def test_chinese_counts_missing_results_and_empty_tables(self):
        data = projection()
        failed = deepcopy(data['items'][0])
        failed.update(item_index=1, group_key=None, result=None, status='technical_failures', execution_status='failed', tool_calls=[], error_code='test_failure')
        data['items'].append(failed)
        book = self.book(data)
        self.assertEqual(book['逐对象汇总']['A3'].value, '第2行')
        self.assertEqual(book['逐对象汇总']['F3'].value, '技术失败')
        self.assertIsNone(book['逐对象汇总']['C3'].value)
        self.assertNotIn('检查状态', book.sheetnames)
        self.assertNotIn('完成度', book.sheetnames)

    def test_soft_truncation_keeps_marker_and_complete_content(self):
        data = projection()
        original = '长' * (EXCEL_CELL_LIMIT + 50)
        data['items'][0]['result']['findings'][0]['reason'] = original
        book = self.book(data); value = book['点评结果']['G2'].value
        self.assertEqual(len(value), EXCEL_CELL_LIMIT)
        self.assertTrue(value.endswith(TRUNCATED_NOTE))
        self.assertIn('完整内容', book.sheetnames)
        self.assertEqual(book.sheetnames[-1], '技术明细')
        content = ''.join(book['完整内容'].cell(r,4).value for r in range(2,book['完整内容'].max_row+1))
        self.assertEqual(content, original)

    def test_table_count_does_not_grow_and_group_labels_replace_hashes(self):
        from app.services.runtime_limits import table_completion
        data = projection(); data['items'][0]['item_key'] = 'internal-hash'
        data['completion'] = table_completion(data, {'kind':data['kind']})
        one = self.book(data)
        data['items'] = [dict(deepcopy(data['items'][0]), item_index=i, group_key=f'SYN-{i:03d}', item_key=f'hash-{i}') for i in range(60)]
        data['completion'] = table_completion(data, {'kind':data['kind']})
        many = self.book(data)
        self.assertEqual(one.sheetnames, many.sheetnames)
        self.assertEqual(many['点评结果'].max_row,61)
        self.assertEqual(many['完成度']['A2'].value,'SYN-000')
        self.assertEqual(many['完成度']['A61'].value,'SYN-059')

    def test_partial_export_lists_every_object(self):
        from app.services.runtime_limits import table_completion
        data = projection(); data['status'] = 'running'
        for i,state in enumerate(['running','pending','failed'],1):
            data['items'].append(dict(item_index=i, group_key=f'SYN-{i}', row_indices=[i+4], result=None, status='pending', execution_status=state, tool_calls=[], deliveries=[]))
        data['completion'] = table_completion(data, {'kind':data['kind']})
        book = self.book(data)
        self.assertEqual(book['逐对象汇总'].max_row,5)
        self.assertEqual([book['逐对象汇总'].cell(r,6).value for r in range(2,6)],['已完成','审核中','排队中','技术失败'])
        self.assertEqual(book['完成度'].max_row,5)
        self.assertEqual(book['点评结果'].max_row,2)
        self.assertTrue(book['逐对象汇总']['G3'].value)

    def test_check_items_reports_merge_sources_completion_and_technical_fields(self):
        item = dict(object_id='bb73-internal', object_name='合成药品', check_id='one', check_label='合成检查',
            conclusion_code='issue', conclusion='需要复核', reason='合成问题', recommendation='请药师确认',
            evidence_floor_verdict='已核对', basis_status=dict(object_original='verified',reference_original='verified'),
            gap_reasons=[], basis=[dict(role='object_original',document_name='合成表',page_no=None,quote='合成原文',unit_id='unit-1',start=0,end=4,quality={'state':'ok'})])
        report = dict(items=[item], completion=dict(status='complete',expected_pairs=1,addressed_pairs=1,resolved_pairs=1,model_submitted_pairs=1,host_missing_pairs=0,stop_reason=None))
        data=projection()
        data['items'][0]['result']=dict(verdict='不合理',check_items_report=report)
        data['completion']=dict(items=[dict(object_id='bb73-internal',label='合成检查',status='done',reason='')])
        book=self.book(data)
        self.assertEqual(book['点评结果']['B2'].value,'0001')
        self.assertEqual(book['检查状态']['B2'].value,'已完成')
        self.assertEqual(book['完成度'].max_row,2)
        self.assertEqual(book['完成度']['A2'].value,'0001')
        self.assertEqual([c.value for c in book['原文依据'][1]],['对象','原行','条目','检查项','依据角色','文档','物理页','原文','原页'])
        self.assertEqual([c.value for c in book['检查状态'][1]],['对象','完成状态','停止原因','药师审核'])
        audit=''.join(str(c.value) for row in book['技术明细'] for c in row)
        self.assertIn('unit-1',audit); self.assertIn('quality',audit); self.assertIn('host_missing_pairs',audit)

    def test_stopped_export_and_formula_like_group_key(self):
        data=projection(); data['status']='cancelled'; obj=data['items'][0]
        obj.update(group_key='=SYN',result=None,status='pending',execution_status='pending')
        book=self.book(data)
        self.assertEqual(book['逐对象汇总']['A2'].value,"'=SYN")
        self.assertEqual(book['逐对象汇总']['F2'].value,'已停止')

    def test_completed_execution_retains_unsubmitted_check_reason(self):
        data=projection()
        data['items'][0]['result']=dict(verdict='需人工',check_items_report=dict(
            items=[dict(check_label='合成检查',conclusion_code='not_checked',reason='模型未提交该项结果',basis=[]),
                   dict(check_label='合成引用',conclusion_code='manual_required',reason='缺少规范原文',basis=[])],
            completion=dict(status='partial')))
        book=self.book(data)
        self.assertEqual(book['逐对象汇总']['F2'].value,'已完成')
        self.assertEqual(book['逐对象汇总']['G2'].value,'合成检查：模型未提交该项结果\n合成引用：缺少规范原文')
