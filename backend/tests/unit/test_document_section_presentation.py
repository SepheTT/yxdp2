"""Pure offline regressions: no settings, database, services or model calls."""
from copy import deepcopy
from io import BytesIO
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from openpyxl import load_workbook
from app.services import document_section_organize as org
from app.services.table_review_export_service import structured_workbook_bytes


class DocumentSectionPresentation(unittest.TestCase):
    def item(self, gaps=None):
        item = org.split_units([dict(kb_chunk_id='chunk', source_unit_id='block', page_no=7,
            text='原文开头用于定位。' * 20, section_path_json=[], gaps=gaps or [])],
            {'exact': {'doc_id': 'doc-id'}})[0]
        item['document_name'] = '资料原文件.pdf'
        return item

    def finish_empty(self, item, *, sources=None, declared=True):
        return org.finish_section(dict(columns=['内容'], rows=[]), dict(findings=[], needs_manual=False),
            item=item, sources=sources if sources is not None else [dict(chunk_id='chunk', source_ref='source',
                delivery_window=[0, item['primary'][0]['end']])],
            reading_progress=[dict(primary=True, item_key=item['item_key'], complete=True)],
            no_entries_reason='本段只有标题，无需整理条目' if declared else None,
            checked_ranges=[dict(range_index=0)] if declared else None)

    def merge(self, item, table, floor):
        return org.merge_results([item], [dict(item_index=0, result=dict(child_run_id='child',
            table=table, evidence_floor=floor))])

    def test_document_display_name_prefers_library_title_then_original_then_id(self):
        for row, expected in [({'doc_title': '库中显示名', 'original_name': '原文件.pdf'}, '库中显示名'),
            ({'doc_title': 'doc-id', 'original_name': '原文件.pdf'}, '原文件.pdf'),
            ({'doc_title': ' ', 'original_name': '原文件.pdf'}, '原文件.pdf'), ({}, 'doc-id')]:
            with patch.object(org, 'fetch_one', return_value=row):
                self.assertTrue(org.document_display_name(None, 'doc-id') == expected)

    def test_missing_original_excerpt_comes_from_exact_ir_and_is_bounded(self):
        units = [dict(unit_id='missing', unit_kind='block', page_no=9),
                 dict(unit_id='table', unit_kind='table', page_no=10)]
        ir = dict(blocks=[dict(block_id='missing', text='定位原文\n' + '甲' * 100)],
            table_cells=[dict(table_id='table', row_index=2, column_index=1, text='第二行'),
                dict(table_id='table', row_index=1, column_index=1, text='表格开头')])
        with patch('app.services.document_ir_repository_service.load_document_ir_view', return_value={'document_ir': ir}) as load:
            org.attach_gap_excerpts(None, 'exact-parse', units)
        self.assertTrue(load.call_args.args == (None, 'exact-parse'))
        self.assertTrue(units[0]['excerpt'].startswith('定位原文 '))
        self.assertTrue(len(units[0]['excerpt']) == 81 and units[0]['excerpt'].endswith('…'))
        self.assertTrue(units[1]['excerpt'] == '表格开头 第二行')

    def test_freeze_uses_library_filename_instead_of_retrieval_id(self):
        exact = SimpleNamespace(doc_id='doc-id', active_projection_id='projection', active_parse_run_id='parse')
        child = dict(kb_chunk_id='chunk', source_unit_id='block', page_no=7, ir_order=0,
            source_ref_json={'block_id': 'block'})
        def metadata(conn, sql, args):
            return {'doc_title': 'doc-id', 'original_name': '资料原文件.pdf'} if 'f.original_name' in sql else None
        with patch('app.services.tool_runtime.search_skill_kb_tool._resolve_bound_doc_ids', return_value=['doc-id']), \
             patch('app.services.document_retrieval_gateway.resolve_retrieval_scope', return_value=SimpleNamespace(canonical_scopes=[exact])), \
             patch('app.services.document_retrieval_gateway.open_canonical_children', return_value=[dict(chunk_id='chunk', text='原文开头', doc_title='doc-id')]), \
             patch('app.services.tool_runtime.read_skill_kb_section_tool.ordered_children', return_value=[child]), \
             patch.object(org, 'identity', return_value={'exact': {'doc_id': 'doc-id'}}), \
             patch.object(org, 'fetch_one', side_effect=metadata), \
             patch.object(org, 'fetch_all', return_value=[dict(unit_id='block', unit_kind='block', page_no=7)]):
            objects = org.freeze_document(None, run_id='run', user_id='user', skill_id='skill')
        self.assertTrue(objects[0]['document_name'] == '资料原文件.pdf')

    def test_gap_locator_survives_finish_merge_and_excel(self):
        item = self.item(['table_matrix_untrusted'])
        item['gaps'].append('unmapped_original_units')
        item['unmapped_units'] = [dict(unit_id='missing', page_no=9, excerpt='未覆盖块的原文开头')]
        table, floor = self.finish_empty(item)
        merged = self.merge(item, table, floor)
        section = merged['sections'][0]
        self.assertTrue(section['entry_status'] == 'no_entries_declared')
        self.assertTrue(section['status'] == 'partial' and section['needs_manual'])
        self.assertTrue(section['gap_units'][0]['excerpt'].startswith('原文开头'))
        self.assertTrue(section['gap_units'][1]['page_no'] == 9)
        book = load_workbook(BytesIO(structured_workbook_bytes(merged)))
        text = book['逐段完成'].cell(2, 6).value
        self.assertTrue('第9页' in text and '未覆盖块的原文开头' in text)
        self.assertTrue('无条目' in book['逐段完成'].cell(2, 4).value)
        self.assertTrue('需人工核对' in book['逐段完成'].cell(2, 4).value)
        self.assertTrue(book['逐段完成'].cell(2, 12).value == '资料原文件.pdf')

    def test_fully_delivered_empty_segment_is_no_entries_without_gap(self):
        item = self.item()
        table, floor = self.finish_empty(item)
        merged = self.merge(item, table, floor)
        self.assertTrue(table['completion']['status'] == 'no_entries_declared')
        self.assertFalse(merged['evidence_floor']['needs_manual'])
        self.assertTrue(merged['completion']['status'] == 'complete')
        self.assertTrue(merged['sections'][0]['gap_units'] == [])
        book = load_workbook(BytesIO(structured_workbook_bytes(merged)))
        self.assertTrue(book['逐段完成'].cell(2, 4).value == '无条目（模型声明）')
        self.assertTrue('只有标题' in book['逐段完成'].cell(2, 6).value)

    def test_empty_without_model_declaration_stays_incomplete(self):
        table, floor = self.finish_empty(self.item(), declared=False)
        self.assertTrue(table['completion']['reason'] == 'no_entries_declaration_missing')
        self.assertTrue(floor['needs_manual'])

    def test_empty_declaration_cannot_hide_unread_original(self):
        item = self.item()
        table, floor = self.finish_empty(item, sources=[])
        merged = self.merge(item, table, floor)
        self.assertTrue(table['completion']['reason'] == 'unread_source')
        gap = merged['sections'][0]['gap_units'][0]
        self.assertTrue(gap['unit_id'] == 'block' and gap['page_no'] == 7)
        self.assertTrue(gap['excerpt'].startswith('原文开头'))
        self.assertTrue(merged['evidence_floor']['needs_manual'])
        self.assertTrue(merged['sections'][0]['entry_status'] is None)

    def test_interrupted_delivery_lists_each_unread_window(self):
        item = self.item()
        gaps = org.unread_gap_units(item, [dict(chunk_id='chunk', delivery_window=[20, 30]),
            dict(chunk_id='chunk', delivery_window=[40, 50])])
        self.assertTrue([(g['start'], g['end']) for g in gaps] ==
            [(0, 20), (30, 40), (50, item['primary'][0]['end'])])

    def test_failed_segment_without_child_artifact_lists_unread_blocks(self):
        item = self.item()
        table = org.merge_results([item], [])
        gap = table['sections'][0]['gap_units'][0]
        self.assertTrue(gap['chunk_id'] == 'chunk' and gap['page_no'] == 7 and gap['excerpt'])

    def test_suffix_cleanup_preserves_unmatched_sources_and_source_only_cells(self):
        for text, expected in [('整理正文（《资料》第7页）', '整理正文'),
            ('整理正文 (《资料》第7页)', '整理正文'),
            ('整理正文（《另一资料》第7页）', '整理正文（《另一资料》第7页）'),
            ('整理正文（《资料》第8页）', '整理正文（《资料》第8页）'),
            ('《资料》第7页', '《资料》第7页'),
            ('（《资料》第7页）', '（《资料》第7页）'),
            ('整理（《资料》第7页）正文', '整理（《资料》第7页）正文'),
            ('整理正文（需减量）', '整理正文（需减量）')]:
            row = dict(cells={'内容': text}, basis=[dict(document_id='d', document_name='资料', page_no=7, quote='原文')])
            org.present_row_sources(row, {})
            self.assertTrue(row['cells']['内容'] == expected)
            self.assertTrue(row['basis'][0]['quote'] == '原文')

    def test_merge_cleans_cells_and_names_without_changing_evidence_or_input(self):
        item = self.item()
        row = dict(cells={'内容': '整理正文（《旧标题》第7页）', '来源文档': 'doc-id', '页码': '《旧标题》第7页'},
            status='已核对依据', review_reasons=[], basis=[dict(document_id='doc-id', document_name='旧标题',
            source_ref='source', page_no=7, quote='原文开头')],
            source_spans=[dict(document_id='doc-id', chunk_id='chunk', start=0, end=4)])
        table = dict(columns=['内容', '来源文档', '页码'], rows=[row], completion=dict(status='complete'))
        before = deepcopy(table)
        merged = self.merge(item, table, dict(findings=[]))
        self.assertTrue(table == before)
        self.assertTrue(merged['rows'][0]['cells']['内容'] == '整理正文')
        self.assertTrue(merged['rows'][0]['cells']['来源文档'] == '资料原文件.pdf')
        self.assertTrue(merged['rows'][0]['basis'][0]['document_name'] == '资料原文件.pdf')
        self.assertTrue(merged['rows'][0]['source_spans'] == row['source_spans'])
        book = load_workbook(BytesIO(structured_workbook_bytes(merged)))
        self.assertTrue(book['整理结果'].cell(2, 1).value == '整理正文')
        self.assertTrue(book['整理结果'].cell(2, 2).value == '资料原文件.pdf')

    def test_legacy_missing_excerpt_does_not_invent_text(self):
        item = self.item()
        item['gaps'] = ['unmapped_original_units']
        item['identity']['unmapped_units'] = ['old-block']
        gaps = org.structure_gap_units(item)
        self.assertTrue(gaps[0]['excerpt'] == '' and gaps[0]['page_no'] is None)


if __name__ == '__main__':
    unittest.main()
