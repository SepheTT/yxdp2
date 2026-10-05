"""R1-R4 regressions using real PDFs and captured OCR; no live OCR or app DB."""
from tests.support.real_recording import require_real_recording
from tests.support import test_env  # noqa: F401
import copy
import json
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api.v1 import patient_records as api
from app.services import patient_record_pages as pages
from app.services import patient_record_access as access
from app.services import patient_record_processing as processing
from tests.unit.test_patient_record_pages import sample, policy, FIXTURES


class PatientRecordReadingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.replays = {}
        with patch('httpx.Client.post', side_effect=AssertionError('real OCR forbidden')):
            for n, numbers in ((3, [40, 58]), (1, [28])):
                with patch.object(pages, 'parse_ocr_batch', side_effect=pages.ReplayOCR(
                        require_real_recording(FIXTURES / f's{n}_mineru_table_first.json'))):
                    result = processing.parse_batch(sample(n), numbers, 'replay', policy())
                cls.replays.update({(n, p.page_no): p for p in result.pages})

    def response(self, n=3, number=40, view=None, mutate=None):
        page = copy.deepcopy(self.replays[n, number])
        transcript = asdict(page)
        units = json.loads(json.dumps(processing.content_units(page)))  # historical M2-B JSON
        if mutate:
            mutate(transcript, units)
        before = copy.deepcopy(units)
        rows = [{**{k: u[k] for k in ('unit_id','page_no','order_index','unit_type','full_text')},
                 **{k+'_json': json.dumps(u[k]) for k in
                    ('table_ref','coordinates','quality','usage_restrictions','source','content')}} for u in units]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'page.json'
            path.write_text(json.dumps(transcript))
            row = dict(parse_run_id='run', page_no=number, status=page.status,
                       recognition_method=page.recognition_method, quality_grade=page.quality_grade,
                       failure_reason=None, attempts=1, updated_at='now',
                       quality_signals_json=json.dumps(transcript['quality_signals']),
                       quality_reasons_json=json.dumps(page.quality_reasons),
                       geometry_json=json.dumps(transcript['geometry']), artifact_path=str(path),
                       artifact_sha256=processing.file_hash(path), raw_response_path=None)
            app = FastAPI()
            app.include_router(api.router)
            app.dependency_overrides[api._reader] = lambda: object()
            app.dependency_overrides[api.get_db] = lambda: object()
            with patch.object(api, '_parse_binding', return_value=({'status':'active'}, {'parse_run_id':'run'})), patch.object(
                    access, 'fetch_one', return_value=row), patch.object(access, 'fetch_all', return_value=rows):
                response = TestClient(app).get(f'/patient-records/versions/version/pages/{number}/content',
                    params={} if view is None else {'view':view})
        self.assertEqual(units, before)
        return response, before

    def data(self, *args, **kwargs):
        response, stored = self.response(*args, **kwargs)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['data'], stored

    def test_p40_selected_reading_order_and_watermark_group(self):
        data, _ = self.data()
        self.assertEqual(data['view'], 'reading')
        self.assertEqual(data['selected_source'], 'ocr')
        self.assertIn('医院', data['units'][0]['full_text'])
        self.assertIn('长期医嘱单', data['units'][1]['full_text'])
        self.assertTrue(all(u['source']['method']=='ocr' for u in data['units']))
        self.assertTrue(data['other_text_collapsed_by_default'])
        self.assertIn('水印', data['other_text_description'])
        self.assertTrue(any('824' in u['full_text'] for u in data['other_text']))

    def test_p40_table_once_structured_and_linked_at_original_order(self):
        data, stored = self.data()
        tables = [u for u in data['units'] if u['unit_type']=='table']
        self.assertEqual(len(tables), 1)
        table = tables[0]
        self.assertIn('<td', table['table_ref']['raw_structure']['html'])
        originals = [u for u in stored if u['unit_id'] in table['related_unit_ids']]
        self.assertEqual({u['source']['collection'] for u in originals}, {'blocks','tables'})
        self.assertLess(data['units'].index(table), len(data['units'])-1)

    def test_scan_restriction_removed_electronic_retained(self):
        scan, _ = self.data()
        electronic, _ = self.data(1, 28)
        scan_tables = [u for u in scan['units'] if u['unit_type']=='table']
        self.assertTrue(scan_tables)
        self.assertFalse(any('数值尚未对齐' in r for u in scan_tables for r in u['content']['structure_issues']))
        self.assertFalse(any('数值尚未对齐' in r for u in scan_tables for r in u['usage_restrictions']))
        self.assertTrue(any('数值尚未对齐' in r for u in electronic['units']
                            if u['unit_type']=='table' for r in u['usage_restrictions']))

    def test_legacy_ocr_coordinates_allow_upright_and_sideways_content(self):
        for number in (40, 58):
            data, _ = self.data(number=number)
            for u in data['units']:
                if u['coordinates'] and u['coordinates']['bbox']:
                    self.assertTrue(u['coordinates']['can_highlight'], u['unit_id'])
                    self.assertEqual(u['quality']['location_quality'], 'exact')
                    self.assertFalse(any('坐标仅供候选' in r for r in u['usage_restrictions']))

    def test_bad_bbox_mapping_and_conversion_degrade_to_page(self):
        def outside(t, units):
            next(u for u in units if u['content'].get('block_id')=='ocr:0')['content']['raw']['bbox'] = [-1, 0, 1001, 50]
        def wrong_page(t, units):
            next(u for u in units if u['content'].get('block_id')=='ocr:0')['content']['raw']['page_idx'] = 999
        def mapping_signal(t, units):
            t['quality_signals'].append({'code':'page_mapping_anomaly','triggered':True})
        def conversion(t, units):
            t['geometry']['derotation_matrix'] = None
        for mutate in (outside, wrong_page, mapping_signal, conversion):
            with self.subTest(mutate=mutate.__name__):
                data, _ = self.data(mutate=mutate)
                self.assertFalse(data['units'][0]['coordinates']['can_highlight'])
                self.assertEqual(data['units'][0]['quality']['location_quality'], 'unavailable')

    def test_all_returns_every_original_unit_and_content_without_storage_mutation(self):
        data, stored = self.data(view='all')
        self.assertEqual(data['view'], 'all')
        self.assertEqual([u['unit_id'] for u in data['units']], [u['unit_id'] for u in stored])
        self.assertEqual([u['content'] for u in data['units']], [u['content'] for u in stored])
        self.assertEqual([u['full_text'] for u in data['units']], [u['full_text'] for u in stored])
        self.assertTrue(all(type(u['structure_defect']) is bool and 'structure_note' in u
                            for u in data['units'] if u['unit_type']=='table'))
        self.assertEqual(data['page']['quality_grade'], self.replays[3,40].quality_grade)

    def test_invalid_view_rejected(self):
        response, _ = self.response(view='invalid')
        self.assertEqual(response.status_code, 422)

    def test_electronic_native_values_preserved_and_ocr_reference_is_explicit(self):
        data, stored = self.data(1, 28)
        tables = [u for u in data['units'] if u['unit_type']=='table']
        self.assertEqual(len(tables), 1)
        table = tables[0]
        self.assertEqual(table['source']['method'], 'text_layer')
        self.assertFalse(table['table_ref']['ocr_structure_reference']['values_authoritative'])
        original_text = [u['full_text'] for u in stored if u['source']['collection']=='blocks'
                         and u['source']['method']=='text_layer' and u['unit_id'] in table['related_unit_ids']]
        self.assertEqual(table['full_text'], '\n'.join(original_text))
        self.assertIn('结构来自 OCR、数值尚未对齐', table['content']['structure_issues'])
        self.assertFalse(table['structure_defect'])
        self.assertEqual(table['structure_note'], '表格结构由图像识别得到，数值以原文文字为准。')
        self.assertEqual(table['quality']['structure_quality'], 'needs_review')
        all_data, _ = self.data(1, 28, view='all')
        all_tables = [u for u in all_data['units'] if u['unit_type']=='table']
        self.assertGreaterEqual(len(all_tables), 3)
        self.assertTrue(all(u['structure_defect'] is False for u in all_tables))
        self.assertTrue(all('structure_note' in u for u in all_tables))

    def test_electronic_table_keeps_its_own_box_not_same_numbered_text_block(self):
        # Text-layer table "native:0" and text block "native:0" are different things;
        # only OCR pairs a table with the layout block sharing its ID.
        data, stored = self.data(1, 28)
        table = next(u for u in data['units'] if u['unit_type']=='table')
        own = next(u for u in stored if u['unit_id']==table['unit_id'])['content']['bbox']
        self.assertEqual(table['coordinates']['bbox'], own)
        self.assertEqual(table['coordinates']['visual_bbox'], own)
        title = next(u for u in data['units'] if u['full_text']=='山东大学附属儿童医院')
        self.assertNotEqual(table['coordinates']['visual_bbox'], title['coordinates']['visual_bbox'])

    def test_explicit_row_column_conflict_is_a_structure_defect(self):
        def conflict(t, units):
            next(u for u in units if u['source']['collection']=='tables'
                 and u['source']['method']=='text_layer')['content']['structure_issues'].append('表格行列冲突')
        data, _ = self.data(1, 28, mutate=conflict)
        table = next(u for u in data['units'] if u['unit_type']=='table')
        self.assertTrue(table['structure_defect'])
        self.assertEqual(table['structure_note'], '表格结构由图像识别得到，数值以原文文字为准。')

    def test_pdf_rotation_converts_display_box_to_native(self):
        def rotate(t, units):
            g = t['geometry']
            width, height = g['width'], g['height']
            g.update(rotation=90, display_width=height, display_height=width,
                     rotation_matrix=[0, 1, -1, 0, height, 0],
                     derotation_matrix=[0, -1, 1, 0, 0, height])
        data, _ = self.data(mutate=rotate)
        first = data['units'][0]
        self.assertTrue(first['coordinates']['can_highlight'])
        import fitz
        recovered = list(fitz.Rect(first['coordinates']['bbox']) * fitz.Matrix(
            first['coordinates']['geometry']['rotation_matrix']))
        for actual, expected in zip(recovered, first['coordinates']['visual_bbox']):
            self.assertAlmostEqual(actual, expected, places=3)

    def test_real_structure_problem_not_hidden(self):
        def broken(t, units):
            for u in units:
                if u['source']['collection']=='tables':
                    u['usage_restrictions'].append('表格没有 HTML 单元格，保留原始草稿')
                    u['content']['structure_issues'].append('表格没有 HTML 单元格，保留原始草稿')
        data, _ = self.data(mutate=broken)
        table = next(u for u in data['units'] if u['unit_type']=='table')
        self.assertIn('表格没有 HTML 单元格，保留原始草稿', table['usage_restrictions'])
        self.assertTrue(table['structure_defect'])
        all_data, _ = self.data(view='all', mutate=broken)
        self.assertTrue(all(u['structure_defect'] for u in all_data['units']
                            if u['unit_type']=='table' and u['source']['method']=='ocr'))
