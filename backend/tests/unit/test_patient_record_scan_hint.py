"""Read-time scan provenance; no patient database or OCR service."""
from tests.support import test_env  # noqa: F401
import unittest
from unittest.mock import patch

from app.services import patient_record_scan_hint as hint
from app.services import patient_record_access as access
from app.services import patient_record_tools as tools
from app.services import patient_record_qa_evidence as evidence
from app.services.patient_record_reading import page_reading_view
from app.services.patient_record_qa_contract import ToolInput


class ScanHintTests(unittest.TestCase):
    def test_reading_projection_marks_only_ocr_block_on_a_mixed_page(self):
        def unit(name, method):
            return {'unit_id': name, 'page_no': 1, 'order_index': 0,
                    'unit_type': 'paragraph', 'full_text': name,
                    'source': {'method': method, 'collection': 'blocks', 'page_no': 1},
                    'content': {'block_id': name, 'bbox': None, 'raw': {}},
                    'coordinates': {}, 'quality': {}, 'usage_restrictions': [], 'table_ref': None}
        transcript = {'page_no': 1, 'selected_source': 'text_layer',
                      'recognition_method': 'text_layer+ocr', 'quality_signals': []}
        result = page_reading_view(transcript, [unit('native', 'text_layer'), unit('image', 'ocr')], view='all')
        by_id = {item['unit_id']: item for item in result['units']}
        self.assertFalse(by_id['native']['scan_origin'])
        self.assertTrue(by_id['image']['scan_origin'])
        self.assertEqual(by_id['image']['recognition'], 'ocr')

    def test_unit_source_wins_over_page_even_on_mixed_or_scanned_page(self):
        self.assertEqual(hint.unit_recognition({'source': {'method': 'ocr'}},
                                                {'recognition_method': 'text_layer+ocr'}), 'ocr')
        self.assertIsNone(hint.unit_recognition({'source': {'method': 'text_layer'}},
                                                 {'recognition_method': 'ocr'}))
        self.assertEqual(hint.unit_recognition({'source': {}},
                                                {'recognition_method': 'ocr'}), 'ocr')
        self.assertIsNone(hint.unit_recognition({'source': {}},
                                                 {'recognition_method': 'text_layer+ocr'}))
        overlay = {'recognition_method': 'text_layer+ocr', 'quality_signals': [
            {'code': 'native_layout', 'value': {'image_coverage': 0.999}}]}
        self.assertTrue(hint.unit_scan_origin({'source': {'method': 'text_layer'}}, overlay))
        self.assertFalse(hint.unit_scan_origin({'source': {'method': 'text_layer'}},
                                               {'recognition_method': 'text_layer+ocr', 'quality_signals': [
                                                   {'code': 'native_layout', 'value': {'image_coverage': 0.3}}]}))
        native_table = {'source': {'method': 'text_layer'}, 'table_ref': {
            'raw_structure': {'rows': [['原文']], 'text': '原文'},
            'ocr_structure_reference': {'raw_structure': {'html': '<table><tr><td>识别</td></tr></table>'}}}}
        self.assertEqual(hint.unit_recognition(native_table, representation='table_text'), 'ocr')
        self.assertIsNone(hint.unit_recognition(native_table, representation='table_text', physical=True))

    def test_search_results_retain_each_matched_unit_origin(self):
        units = [{'unit_id': method, 'page_no': 1, 'full_text': '药',
                  'source': {'method': method}} for method in ('ocr', 'text_layer')]
        def read(*args, **kwargs):
            return {'units': units, 'page': {'recognition_method': 'text_layer+ocr',
                    'quality_grade': '较可靠'}, 'selected_source': 'text_layer'}
        result = access.scan_search(None, {}, {}, [{'page_no': 1, 'status': 'success'}],
                                    ['药'], reader=read, physical=True, include_other_text=True)
        self.assertEqual({item['unit_id']: item.get('recognition') for item in result['items']},
                         {'ocr': 'ocr', 'text_layer': None})

    def test_fact_sources_use_stored_unit_source_not_page_grade(self):
        facts = [{'sources': [{'unit_id': 'ocr', 'page_no': 1},
                              {'unit_id': 'native', 'page_no': 1}]}]
        rows = [{'unit_id': 'ocr', 'source_json': '{"method":"ocr"}',
                 'recognition_method': 'text_layer+ocr'},
                {'unit_id': 'native', 'source_json': '{"method":"text_layer"}',
                 'recognition_method': 'text_layer+ocr'}]
        with patch.object(hint, 'fetch_all', return_value=rows):
            hint.annotate_fact_sources(None, 'parse', facts)
        self.assertEqual(facts[0]['sources'][0]['recognition'], 'ocr')
        self.assertTrue(facts[0]['sources'][0]['scan_origin'])
        self.assertNotIn('recognition', facts[0]['sources'][1])
        self.assertNotIn('scan_origin', facts[0]['sources'][1])

    def test_image_dominated_existing_text_layer_is_scan_origin_and_handwriting_stays_page_level(self):
        facts = [{'sources': [{'unit_id': 'overlay', 'page_no': 25}]}]
        signals = [{'code': 'native_layout', 'value': {'image_coverage': 0.999}},
                   {'code': 'suspected_handwriting', 'triggered': True}]
        row = {'unit_id': 'overlay', 'source_json': '{"method":"text_layer"}',
               'recognition_method': 'text_layer+ocr', 'quality_signals_json': __import__('json').dumps(signals)}
        with patch.object(hint, 'fetch_all', return_value=[row]):
            hint.annotate_fact_sources(None, 'parse', facts)
        source = facts[0]['sources'][0]
        self.assertTrue(source['scan_origin'])
        self.assertNotIn('recognition', source)
        self.assertTrue(source['page_handwriting_signal'])

    def test_tool_source_receipt_and_result_carry_ocr_origin(self):
        ctx = {'qa_run_id': 'r', 'generation_id': 'g', 'version_id': 'v',
               'parse_run_id': 'p', 'directory': {'items': []}}
        fact = {'occurrence_id': 'o', 'quality': 'confirmed', 'sources': [
            {'version_id': 'v', 'parse_run_id': 'p', 'unit_id': 'u', 'page_no': 1,
             'excerpt': '药'}]}
        seen = []
        def register(conn, context, call_id, **kwargs):
            seen.append(kwargs)
            return {'source_ref': 's', 'page_no': kwargs['page_no'],
                    'recognition': kwargs.get('recognition'), 'scan_origin': kwargs.get('scan_origin')}
        with patch.object(tools, 'metadata', return_value={}), \
             patch.object(tools.facts, 'list_facts', return_value={'items': [fact], 'total': 1}), \
             patch.object(hint, 'fetch_all', return_value=[
                 {'unit_id': 'u', 'source_json': '{"method":"ocr"}', 'recognition_method': 'ocr'}]), \
             patch.object(evidence, 'register', side_effect=register):
            result = tools._patient_record_list_records(None, ctx, {}, {},
                ToolInput(tool='patient_record_list_records', binding_revision=1, category='diagnosis'), 'c')
        self.assertEqual(seen[0]['recognition'], 'ocr')
        self.assertEqual(result['items'][0]['sources'][0]['recognition'], 'ocr')
        self.assertIn('扫描识别', result['items'][0]['notice'])

    def test_read_tool_marks_scanned_pdf_text_layer_in_source_and_card(self):
        ctx = {'qa_run_id': 'r', 'version_id': 'v', 'parse_run_id': 'p'}
        page = {'status': 'success', 'quality_grade': '较可靠',
                'recognition_method': 'text_layer+ocr', 'quality_signals': [
                    {'code': 'native_layout', 'value': {'image_coverage': 1.0}}]}
        unit = {'unit_id': 'u', 'page_no': 25, 'unit_type': 'paragraph', 'full_text': '误识别',
                'source': {'method': 'text_layer'}, 'quality': {}}
        seen = []
        def register(conn, context, call_id, **kwargs):
            seen.append(kwargs)
            return {'source_ref': 's', 'page_no': kwargs['page_no'],
                    'scan_origin': kwargs.get('scan_origin')}
        with patch.object(access, 'page_content', return_value={'page': page, 'units': [unit]}), \
             patch.object(evidence, 'register', side_effect=register):
            result = tools._patient_record_read_original(None, ctx, {}, {},
                ToolInput(tool='patient_record_read_original', binding_revision=1, page_no=25), 'c')
        self.assertTrue(seen[0]['scan_origin'])
        self.assertNotIn('recognition', seen[0])
        self.assertTrue(result['items'][0]['source']['scan_origin'])
        self.assertIn('扫描识别', result['items'][0]['notice'])

    def test_citation_cannot_invert_stored_scan_origin(self):
        record = {'source_ref': 's', 'qa_run_id': 'r', 'returned_to': 'u',
                  'citation_eligible': True, 'returned': True, 'start': 0, 'end': 1,
                  'excerpt': '药', 'content_hash': evidence.digest('药'), 'scan_origin': True}
        self.assertTrue(evidence.valid_subset(record, {'source_ref': 's', 'scan_origin': True},
                                              qa_run_id='r', user_id='u'))
        self.assertFalse(evidence.valid_subset(record, {'source_ref': 's', 'scan_origin': False},
                                               qa_run_id='r', user_id='u'))

    def test_search_tool_and_overview_expose_scan_origin(self):
        ctx = {'qa_run_id': 'r', 'version_id': 'v', 'parse_run_id': 'p',
               'directory': {'items': []}, 'session_id': 's', '_user': None}
        match = {'unit_id': 'u', 'page_no': 25, 'representation': 'full_text',
                 'match_start': 0, 'match_end': 1, 'quality_grade': '较可靠',
                 'snippet': {'before': '', 'match': '药', 'after': ''}, 'scan_origin': True}
        captured = []
        def register(conn, context, call_id, **kwargs):
            captured.append(kwargs)
            return {'source_ref': 's', 'scan_origin': kwargs.get('scan_origin'), 'page_no': 25}
        with patch.object(access, 'scan_search', return_value={
                'items': [match], 'match_count': 1, 'unsearched_pages': []}), \
             patch.object(tools.processing, 'page_rows', return_value=[]), \
             patch.object(evidence, 'register', side_effect=register):
            result = tools._patient_record_search(None, ctx, {}, {'parse_run_id': 'p'},
                ToolInput(tool='patient_record_search', binding_revision=1, keywords=['药']), 'c')
        self.assertTrue(captured[0]['scan_origin'])
        self.assertTrue(result['items'][0]['source']['scan_origin'])
        self.assertIn('扫描识别', result['items'][0]['notice'])
        page = {'page_no': 25, 'status': 'success', 'quality_grade': '较可靠',
                'recognition_method': 'text_layer+ocr', 'quality_signals_json':
                    '[{"code":"native_layout","value":{"image_coverage":1.0}}]'}
        with patch.object(tools.processing, 'page_rows', return_value=[page]), \
             patch.object(tools.chat, 'binding_view', return_value={}), \
             patch.object(tools, 'metadata', return_value={}), \
             patch.object(tools.facts, 'progress', return_value={}):
            overview = tools._patient_record_overview(None, ctx, {}, {'parse_run_id': 'p'},
                ToolInput(tool='patient_record_overview', binding_revision=1), 'c')
        self.assertEqual(overview['scan_origin_pages'], [25])
        self.assertIn('扫描识别', overview['notice'])


if __name__ == '__main__':
    unittest.main()
