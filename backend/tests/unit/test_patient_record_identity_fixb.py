"""B1/B2 regressions through the electronic PDF runtime, not OCR fixtures."""
from tests.support import test_env  # noqa: F401
from pathlib import Path
import unittest
from unittest.mock import patch
import fitz
from app.services import patient_record_identity as service

SAMPLE = Path(__file__).resolve().parents[3] / 'docs/病历导出/山东省_济南市儿童医院_1217263_20260301.pdf'


class ElectronicIdentityTests(unittest.TestCase):
    def test_real_sample_runtime(self):
        with patch('app.parsing.pdf_router.parse_pdf_routed', side_effect=AssertionError('electronic page used OCR')), patch.object(
                service, 'model_candidates', side_effect=ValueError('MODEL_NOT_AUTHORIZED')):
            result = service.collect_candidates(SAMPLE, 'regression-sample1', {})
        self.assertEqual(result['status'], 'found')
        self.assertEqual(len(result['pages']), 2)
        self.assertTrue(all(p['source'] == 'pymupdf' for p in result['pages']))
        pairs = {(v['field'], v['value']) for v in result['candidates']}
        self.assertIn(('medical_record_no', '1217263'), pairs)
        self.assertIn(('admission_count', '2'), pairs)
        self.assertTrue(pairs & {('hospital', '济南市儿童医院'), ('hospital', '山东大学附属儿童医院')})
        self.assertFalse(any(v['value'] in {'A', '凡可由医院'} for v in result['candidates']))
        for candidate in result['candidates']:
            page = result['pages'][candidate['page_no'] - 1]
            self.assertIn(candidate['value'], candidate['snippet'])
            self.assertIn(candidate['snippet'], page['text'])
            self.assertTrue(candidate['locations'])
        first = service.extract_rules(result['pages'][0])
        self.assertIn(('medical_record_no', '1217263'), {(v['field'], v['value']) for v in first})

    def test_text_rules_never_cross_lines_and_validate_numbers(self):
        page = {'page_no': 1, 'text': '病案号：\n123456\n住院号：A\n门诊号：123\n第\n2次住院\n身份证号：1234567890123456789'}
        self.assertEqual(service.extract_rules(page), [])

    def test_hospital_requires_whole_heading_even_for_model(self):
        page = {'page_no': 2, 'text': '济南市儿童医院\n凡可由医院提供的检查资料均应附上。\n患者转至某某医院就诊。'}
        self.assertEqual([(v['field'], v['value']) for v in service.extract_rules(page)], [('hospital', '济南市儿童医院')])
        proposals = [{'field': 'hospital', 'value': '凡可由医院', 'snippet': '凡可由医院'},
                     {'field': 'hospital', 'value': '某某医院', 'snippet': '患者转至某某医院就诊。'}]
        self.assertEqual(service.ground_candidates(page, proposals, method='model'), [])

    def test_below_label_and_nearest_right_value(self):
        with fitz.open() as pdf:
            p = pdf.new_page()
            p.insert_text((30, 50), '病案号：', fontname='china-s', fontsize=10)
            p.insert_text((30, 64), '123456', fontsize=10)
            p.insert_text((200, 64), '999999', fontsize=10)
            p.insert_text((30, 110), '住院号：', fontname='china-s', fontsize=10)
            p.insert_text((85, 110), '456789', fontsize=10)
            p.insert_text((200, 110), '888888', fontsize=10)
            page = service._read_page(pdf, 0, {}, 'test')
        pairs = {(v['field'], v['value']) for v in service.extract_rules(page)}
        self.assertEqual(pairs, {('medical_record_no', '123456'), ('inpatient_no', '456789')})

    def test_rotated_page_records_parser_transforms(self):
        with fitz.open(SAMPLE) as pdf:
            pdf[0].set_rotation(90)
            page = service._read_page(pdf, 0, {}, 'test')
        self.assertEqual(page['geometry']['rotation'], 90)
        self.assertIn('derotation_matrix', page['geometry'])
        self.assertTrue(page['blocks'])
        self.assertTrue(all('visual_bbox' in b for b in page['blocks']))

    def test_below_label_in_multiple_columns_and_distance_limit(self):
        with fitz.open() as pdf:
            p = pdf.new_page()
            p.insert_text((30, 50), '病案号：', fontname='china-s', fontsize=10)
            p.insert_text((200, 50), '住院号：', fontname='china-s', fontsize=10)
            p.insert_text((30, 64), '123456', fontsize=10)
            p.insert_text((200, 64), '654321', fontsize=10)
            p.insert_text((30, 110), '门诊号：', fontname='china-s', fontsize=10)
            p.insert_text((30, 165), '999999', fontsize=10)
            page = service._read_page(pdf, 0, {}, 'test')
        pairs = {(v['field'], v['value']) for v in service.extract_rules(page)}
        self.assertEqual(pairs, {('medical_record_no', '123456'), ('inpatient_no', '654321')})

    def test_invalid_identifier_token_is_not_truncated(self):
        page = {'page_no': 1, 'text': '病案号：1234@ABC\n住院号：1234+5678'}
        self.assertEqual(service.extract_rules(page), [])

    def test_model_coordinates_are_ignored(self):
        page = {'page_no': 1, 'text': '住院号：12345', 'blocks': [
            {'text': '住院号：12345', 'bbox': [1, 2, 30, 40]}]}
        result = service.ground_candidates(page, [{'field': 'inpatient_no', 'value': '12345',
            'snippet': '住院号：12345', 'bbox': [99, 99, 999, 999], 'locations': [{'bbox': [9, 9, 9, 9]}]}], method='model')
        self.assertEqual(result[0]['locations'], page['blocks'])

    def test_empty_column_does_not_borrow_number_below_neighbor_label(self):
        with fitz.open() as pdf:
            p = pdf.new_page()
            p.insert_text((30, 50), '病案号：', fontname='china-s', fontsize=10)
            p.insert_text((200, 50), '住院号：', fontname='china-s', fontsize=10)
            p.insert_text((200, 64), '654321', fontsize=10)
            page = service._read_page(pdf, 0, {}, 'test')
        self.assertEqual({(v['field'], v['value']) for v in service.extract_rules(page)},
                         {('inpatient_no', '654321')})
