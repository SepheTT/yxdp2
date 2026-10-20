"""M2-A: original PDFs + captured cloud responses; never call the network."""
from tests.support import test_env  # noqa: F401
import json
import re
import hashlib
import tempfile
from types import SimpleNamespace
from pathlib import Path
import unittest
from unittest.mock import patch

import fitz
from app.services import patient_record_pages as service

ROOT = Path(__file__).resolve().parents[3]
from tests.support.real_recording import REAL_EVIDENCE, require_real_recording
FIXTURES = REAL_EVIDENCE / 'emr-probe-2026-09-26'

def sample(number):
    return require_real_recording(REAL_EVIDENCE / 'samples' / f's{number}.pdf')


def policy():
    return {'ocr': {'configured': True, 'mode': 'external_authorized',
                    'endpoint': service.get_settings().vlm_ocr_api_base}}


class PatientRecordPagesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.results = {}
        # Patch both network and DB boundaries: regressions must stay offline.
        with patch('httpx.Client.post', side_effect=AssertionError('network forbidden')), patch(
                'app.services.patient_record_identity.get_conn', side_effect=AssertionError('DB forbidden')):
            for n in (1, 2, 3):
                replay = service.ReplayOCR(require_real_recording(FIXTURES / f's{n}_mineru_table_first.json'))
                with patch.object(service, 'parse_ocr_batch', side_effect=replay):
                    cls.results[n] = service.parse_patient_record(sample(n), policy=policy())

    def test_real_electronic_all_pages_and_tables(self):
        pages = self.results[1].pages
        self.assertEqual([p.page_no for p in pages], list(range(1, 50)))
        for n in (34, 35, 49):
            self.assertTrue(pages[n-1].needs_ocr or pages[n-1].status == 'suspected_blank')
        for n in (24, 28):
            self.assertTrue(pages[n-1].table_detected)
            self.assertTrue(pages[n-1].tables)
            self.assertEqual(pages[n-1].selected_source, 'text_layer')
            self.assertIn('数值尚未对齐', pages[n-1].selection_reason)
        blocks = [b for b in pages[27].blocks if b.source == 'text_layer']
        # The PDF explicitly spaces this title; retain those original glyphs.
        title = next(b.order for b in blocks if '长期医嘱单' in re.sub(r'\s+', '', b.text))
        medication = next(b.order for b in blocks if '医嘱内容' in b.text)
        self.assertLess(title, medication)

    def test_watermark_scan_uses_ocr(self):
        pages = self.results[2].pages
        self.assertEqual(len(pages), 17)
        self.assertTrue(all(p.page_kind == 'scan' and p.needs_ocr for p in pages))
        self.assertTrue(all(p.selected_source == 'ocr' for p in pages))
        self.assertTrue(all(p.quality_grade == '较可靠' for p in pages))
        self.assertTrue(all(len(p.ocr_raw) > len(p.text_layer_raw) for p in pages))

    def test_long_scan_blank_and_handwriting(self):
        pages = self.results[3].pages
        self.assertEqual([p.page_no for p in pages], list(range(1, 120)))
        for n in (9, 21, 24, 33):
            self.assertIn(pages[n-1].status, ('suspected_blank', 'low_confidence'))
            self.assertTrue(pages[n-1].unrecognized_regions)
            self.assertIn('watermark_only', [s.code for s in pages[n-1].quality_signals if s.triggered])
        self.assertIn(pages[56].quality_grade, ('需核对', '低可信度'))
        self.assertIn('suspected_handwriting', [s.code for s in pages[56].quality_signals if s.triggered])
        self.assertTrue(pages[-1].ocr_raw)
        low_pages = {9, 21, 22, 23, 24, 33}
        for page in pages:
            expected = ('低可信度' if page.page_no in low_pages else
                        # p19 is a report without a dense table grid; p55 stops mid-table.
                        '需核对' if page.page_no == 55 or 57 <= page.page_no <= 114 else '较可靠')
            self.assertEqual(page.quality_grade, expected, page.page_no)

    def test_sample_electronic_pages_are_reliable(self):
        for p in self.results[1].pages:
            if p.page_kind.startswith('electronic'):
                self.assertEqual(p.quality_grade, '较可靠', p.page_no)
        self.assertEqual(self.results[1].pages[33].quality_grade, '疑似空白')
        self.assertEqual(self.results[1].pages[34].selected_source, 'ocr')
        self.assertEqual(self.results[1].pages[48].selected_source, 'ocr')

    def test_record_only_signals_cannot_lower_grade(self):
        import copy
        page = copy.deepcopy(self.results[2].pages[0])
        page.quality_signals = []
        for severity in ('info', 'review', 'low', 'failed'):
            service._signal(page, 'record_only', 123, True, 'record only', severity,
                            affects_grade=False)
        service._grade(page)
        self.assertEqual(page.quality_grade, '较可靠')
        self.assertEqual(page.quality_reasons, [])
        for result in self.results.values():
            for page in result.pages:
                self.assertTrue(all(not s.affects_grade for s in page.quality_signals
                                    if s.code in {'native_layout', 'ocr_coordinate_frame_unverified',
                                                  'invalid_or_missing_bbox', 'table_structure_missing'}))
        self.assertIn('ocr_coordinate_frame_unverified', self.results[2].location_metadata)

    def apply_synthetic_ocr(self, text, items=None, *, native='', rotation=0, landscape=False):
        with fitz.open() as doc:
            pdf_page = doc.new_page(width=800 if landscape else 600, height=600 if landscape else 800)
            page = service.inspect_page(pdf_page, 1, 'synthetic')
        page.page_kind = 'scan'
        page.text_layer_raw = native
        page.geometry.rotation = rotation
        page.quality_signals = [s for s in page.quality_signals if s.code == 'native_layout']
        service._apply_ocr(page, {'text': text}, items or [], 'offline', {})
        return page

    def test_location_and_structure_do_not_grade_transcription(self):
        for rotation, landscape in ((0, False), (90, False), (0, True)):
            page = self.apply_synthetic_ocr('Normal printed body text',
                [{'type': 'table', 'content': {'text': '5 mg'}, 'bbox': None}],
                rotation=rotation, landscape=landscape)
            self.assertEqual(page.quality_grade, '较可靠')
            self.assertEqual(any(s.code == 'page_location_unverified' for s in page.quality_signals),
                             bool(rotation or landscape))
            self.assertTrue(page.tables[0].structure_issues)

    def test_image_risk_requires_large_body_region_and_text_evidence(self):
        for bbox, text, expected in (([100, 200, 200, 250], '正文', '较可靠'),
                                     ([100, 200, 900, 800], 'Logo', '较可靠'),
                                     ([100, 0, 900, 90], '正文', '较可靠'),
                                     ([100, 200, 900, 800], '未识别正文', '需核对')):
            page = self.apply_synthetic_ocr('Printed body content ' * 10,
                [{'type': 'image', 'bbox': bbox, 'content': {'text': text}}])
            self.assertEqual(page.quality_grade, expected)
            self.assertTrue(any(s.code == 'untranscribed_image' and s.triggered for s in page.quality_signals))
            self.assertTrue(page.image_regions)

    def test_scan_numeric_conflict_requires_same_labeled_value(self):
        conflict = self.apply_synthetic_ocr('剂量: 6 mg', native='剂量: 5 mg')
        self.assertEqual(conflict.quality_grade, '低可信度')
        unrelated = self.apply_synthetic_ocr('剂量: 6 mg', native='年龄: 5 岁')
        self.assertEqual(unrelated.quality_grade, '较可靠')
        equivalent = self.apply_synthetic_ocr('剂量: 5.0 mg', native='剂量: 5 mg')
        self.assertEqual(equivalent.quality_grade, '较可靠')

    def test_printed_handwriting_instructions_and_signature_header_are_records_only(self):
        for text in ('请手写“我同意”并签名', '护士签名'):
            page = self.apply_synthetic_ocr(text)
            self.assertEqual(page.quality_grade, '较可靠')
            signal = next(s for s in page.quality_signals if s.code == 'suspected_handwriting')
            self.assertTrue(signal.triggered)
            self.assertFalse(signal.affects_grade)

    def test_real_content_risks_still_grade(self):
        for text, code in (('watermark\n' * 4, 'watermark_only'),
                           ('body \ufffd\ufffd\ufffd', 'ocr_garbled_text'),
                           ('护理记录 手写', 'suspected_handwriting'),
                           ('\n'.join(['repeated line '+str(n) for n in range(5)] * 4),
                            'ocr_abnormal_repetition')):
            page = self.apply_synthetic_ocr(text)
            self.assertIn(page.quality_grade, ('需核对', '低可信度'))
            self.assertTrue(any(s.code == code and s.triggered and s.affects_grade
                                for s in page.quality_signals))

    def test_unauthorized_never_calls_ocr(self):
        with patch.object(service, 'parse_ocr_batch', side_effect=AssertionError('unauthorized')) as call:
            result = service.parse_patient_record(sample(2), policy={})
        call.assert_not_called()
        self.assertTrue(all(p.status == 'failed' and 'OCR 未授权' in p.failure_reason for p in result.pages))

    def test_reversed_batch_and_response_order_mapping(self):
        replay = service.ReplayOCR(require_real_recording(FIXTURES / 's2_mineru_table_first.json'), reverse=True)
        with patch.object(service, 'parse_ocr_batch', side_effect=replay), patch.object(
                service, '_batch_indices', side_effect=lambda indices, limit: [indices[9:], indices[:9]]):
            result = service.parse_patient_record(sample(2), policy=policy())
        for expected, actual in zip(self.results[2].pages, result.pages):
            self.assertEqual((actual.page_no, actual.ocr_raw), (expected.page_no, expected.ocr_raw))

    def test_missing_duplicate_and_nested_wrong_page_fail_closed(self):
        replay = service.ReplayOCR(require_real_recording(FIXTURES / 's2_mineru_table_first.json'))
        for mutation in ('missing', 'duplicate', 'nested'):
            def broken(path, *, physical_pages):
                result = replay(path, physical_pages=physical_pages)
                if mutation == 'missing':
                    result.pages.pop(0)
                elif mutation == 'duplicate':
                    result.pages[0]['page_no'] = result.pages[1]['page_no']
                else:
                    result.metadata['structured_content']['pages'][0]['items'][0]['page_idx'] = 999
                return result
            with self.subTest(mutation=mutation), patch.object(service, 'parse_ocr_batch', side_effect=broken):
                result = service.parse_patient_record(sample(2), policy=policy())
            self.assertTrue(any(p.status == 'failed' for p in result.pages))
            self.assertTrue(any(s.code == 'page_mapping_anomaly' and s.triggered
                                for p in result.pages for s in p.quality_signals))

    def test_failed_page_does_not_poison_other_pages(self):
        replay = service.ReplayOCR(require_real_recording(FIXTURES / 's2_mineru_table_first.json'))
        def fail_one(path, *, physical_pages):
            result = replay(path, physical_pages=physical_pages)
            for page in result.pages:
                if physical_pages[page['page_no']-1] == 3:
                    page['source'] = 'ocr_failed'
            return result
        with patch.object(service, 'parse_ocr_batch', side_effect=fail_one):
            result = service.parse_patient_record(sample(2), policy=policy())
        self.assertEqual([p.page_no for p in result.pages if p.status == 'failed'], [3])

    def test_numeric_conflict_never_replaces_native_values(self):
        replay = service.ReplayOCR(require_real_recording(FIXTURES / 's1_mineru_table_first.json'))
        def conflict(path, *, physical_pages):
            result = replay(path, physical_pages=physical_pages)
            for p in result.pages:
                if physical_pages[p['page_no']-1] == 28:
                    p['text'] += '\n999999.123 mg'
            return result
        with patch.object(service, 'parse_ocr_batch', side_effect=conflict):
            page = service.parse_patient_record(sample(1), policy=policy()).pages[27]
        self.assertEqual(page.selected_text, '\n'.join(b.text for b in page.blocks if b.source == 'text_layer'))
        self.assertTrue(any(s.code == 'numeric_conflict' and s.triggered for s in page.quality_signals))
        self.assertEqual(page.quality_grade, '较可靠')
        self.assertTrue(all(not s.affects_grade for s in page.quality_signals if s.code == 'numeric_conflict'))
        self.assertTrue(all('表格结构与原文数值尚未对齐' in t.structure_issues for t in page.tables))

    def test_original_response_and_every_structured_item_retained(self):
        for n, result in self.results.items():
            source = json.loads((require_real_recording(FIXTURES / f's{n}_mineru_table_first.json')).read_text())
            for page in result.pages:
                if not page.needs_ocr:
                    continue
                expected = next(p for p in source['metadata']['structured_content']['pages']
                                if p['page_idx'] == page.page_no-1)
                self.assertEqual(len([b for b in page.blocks if b.source == 'ocr']), len(expected['items']))
                self.assertIn(page.raw_response_hash, result.raw_responses)
                self.assertIsNotNone(page.raw_response_page_no)
                self.assertTrue(any(mapping[page.raw_response_page_no-1] == page.page_no
                                    for mapping in result.raw_responses[page.raw_response_hash]['batch_mappings']))

    def test_multicolumn_and_rotation(self):
        with fitz.open() as doc:
            p = doc.new_page(width=600, height=800)
            # Deliberately create the right column first, with interleaved y.
            for x, y, text in [(330, 90, 'RIGHT ONE'), (330, 120, 'RIGHT TWO'),
                               (40, 90, 'LEFT ONE'), (40, 120, 'LEFT TWO'),
                               (40, 40, 'A FULL WIDTH HEADING ACROSS BOTH COLUMNS')]:
                p.insert_text((x, y), text)
            p.set_rotation(90)
            result = service.inspect_page(p, 1, 'test')
            text = '\n'.join(b.text for b in result.blocks)
            self.assertLess(text.index('LEFT TWO'), text.index('RIGHT ONE'))
            self.assertEqual(result.geometry.rotation, 90)
            for b in result.blocks:
                recovered = fitz.Rect(b.visual_bbox) * fitz.Matrix(result.geometry.derotation_matrix)
                for actual, expected in zip(recovered, b.bbox):
                    self.assertAlmostEqual(actual, expected, places=3)

    def test_short_text_retained_and_blank_not_silently_success(self):
        with fitz.open() as doc:
            p = doc.new_page()
            p.insert_text((20, 20), '5 mg')
            result = service.inspect_page(p, 1, 'test')
            self.assertIn('5 mg', result.selected_text)
            blank = service.inspect_page(doc.new_page(), 2, 'test')
            self.assertEqual(blank.status, 'suspected_blank')

    def test_transport_failure_isolates_bad_page(self):
        replay = service.ReplayOCR(require_real_recording(FIXTURES / 's2_mineru_table_first.json'))
        def fail_one(path, *, physical_pages):
            if 3 in physical_pages:
                raise RuntimeError('failed page')
            return replay(path, physical_pages=physical_pages)
        with patch.object(service, 'parse_ocr_batch', side_effect=fail_one):
            result = service.parse_patient_record(sample(2), policy=policy())
        self.assertEqual([p.page_no for p in result.pages if p.status == 'failed'], [3])

    def test_batch_limit_is_not_document_limit_and_actual_subpdf(self):
        replay = service.ReplayOCR(require_real_recording(FIXTURES / 's2_mineru_table_first.json'))
        settings = SimpleNamespace(vlm_ocr_max_pages=3, vlm_ocr_api_base='https://offline.invalid')
        seen = []
        def inspect(path, *, physical_pages):
            with fitz.open(path) as batch, fitz.open(sample(2)) as original:
                self.assertLessEqual(len(batch), 3)
                for i, physical in enumerate(physical_pages):
                    self.assertEqual(batch[i].get_text(), original[physical-1].get_text())
            seen.extend(physical_pages)
            return replay(path, physical_pages=physical_pages)
        with patch.object(service, 'get_settings', return_value=settings), patch.object(
                service, 'parse_ocr_batch', side_effect=inspect):
            result = service.parse_patient_record(sample(2), policy=policy())
        self.assertEqual(sorted(seen), list(range(1,18)))
        self.assertEqual(len(result.pages), 17)
        self.assertFalse(any(p.status == 'failed' for p in result.pages))

    def test_missing_structure_and_bad_bbox_are_visible(self):
        replay = service.ReplayOCR(require_real_recording(FIXTURES / 's2_mineru_table_first.json'))
        def broken(path, *, physical_pages):
            r = replay(path, physical_pages=physical_pages)
            r.metadata['structured_content']['pages'].pop(0)
            r.metadata['structured_content']['pages'][0]['items'][0]['bbox'] = [-10, 0, 1001, 100]
            return r
        with patch.object(service, 'parse_ocr_batch', side_effect=broken):
            result = service.parse_patient_record(sample(2), policy=policy())
        self.assertEqual(result.pages[0].status, 'failed')
        self.assertTrue(any(s.code == 'invalid_or_missing_bbox' and s.triggered for s in result.pages[1].quality_signals))

    def test_batch_transport_raw_retention_is_opt_in(self):
        import httpx
        from app.parsing import vlm_ocr_parser as parser
        recorded = json.loads((require_real_recording(FIXTURES / 's2_mineru_table_first.json')).read_text())
        raw = {'md_results': recorded['text'], 'data_info': {'num_pages': 17},
               'layout_details': [[{'content': p['text'], 'index': 0}] for p in recorded['pages']],
               'structured_content': recorded['metadata']['structured_content']}
        response = httpx.Response(200, json=raw)
        settings = SimpleNamespace(vlm_ocr_max_pages=100, vlm_ocr_api_base='https://offline.invalid',
                                   vlm_ocr_internal_token='offline', vlm_ocr_model='mineru',
                                   vlm_ocr_timeout_seconds=1, vlm_ocr_retry_local_timeout=False)
        with patch.object(parser, 'get_settings', return_value=settings), patch.object(
                parser, '_post_layout_parsing_with_retries', return_value=response):
            default = parser._parse_pdf_batch_with_vlm(sample(2))
            retained = parser._parse_pdf_batch_with_vlm(sample(2), preserve_raw_response=True)
        self.assertNotIn('raw_response', default.metadata)
        self.assertEqual(retained.metadata['raw_response'], raw)
        self.assertEqual(retained.metadata['raw_response_transport_sha256'], hashlib.sha256(response.content).hexdigest())

    def test_cli_without_policy_is_offline(self):
        import subprocess
        import sys
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / 'result.json'
            completed = subprocess.run([sys.executable, '-m', 'app.services.patient_record_pages',
                                        str(sample(2)), '--out', str(out)], capture_output=True, text=True)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            result = json.loads(out.read_text())
        self.assertEqual(len(result['pages']), 17)
        self.assertTrue(all(p['status'] == 'failed' and p['failure_reason'] == 'OCR 未授权'
                            for p in result['pages']))



class GarbledTextLayerTests(unittest.TestCase):
    """A text layer that cannot become text is transcribed by OCR, not read as the page."""

    @staticmethod
    def _page(doc, text, *, unmappable=False):
        page = doc.new_page()
        page.insert_text((72, 72), text, fontname='Times-Roman')
        if unmappable:
            xref = page.get_fonts(full=True)[0][0]
            differences = ' '.join(f'{code} /G{code:02X}' for code in range(33, 127))
            doc.xref_set_key(xref, 'Encoding', f'<</Type/Encoding/Differences[{differences}]>>')
        return page

    def test_unmappable_font_page_goes_to_ocr_without_native_blocks(self):
        with fitz.open() as doc:
            result = service.inspect_page(self._page(doc, 'Admission record 0123456789 ABCDEFGHIJ', unmappable=True), 1, 'test')
        self.assertEqual((result.page_kind, result.needs_ocr), ('scan', True))
        self.assertEqual(result.blocks, [])
        self.assertTrue(result.text_layer_raw.strip())
        signal = next(s for s in result.quality_signals if s.code == 'text_layer_unusable')
        self.assertEqual(signal.value, 'font_unmappable')

    def test_control_character_text_layer_is_unusable(self):
        with fitz.open() as doc:
            page = self._page(doc, 'placeholder')
            garbage = 'RES%&!\x14\x1aIV`R\x02\x11ESR\x01\x95' * 4
            self.assertEqual(service._text_layer_unusable(page, garbage), 'control_characters')
            self.assertIsNone(service._text_layer_unusable(page, '入院记录 主诉：上腹痛3天\t体温 36.5℃'))

    def test_ocr_chinese_overrides_a_text_layer_without_any(self):
        with fitz.open() as doc:
            page = service.inspect_page(self._page(doc, 'RES%&IV`R ESRVo/Y.%S Oe' * 3), 1, 'test')
        page.page_kind, page.needs_ocr = 'electronic_mixed', True
        chinese = '入院记录 主诉：上腹部疼痛三天，伴恶心呕吐，无发热，既往体健。'
        service._apply_ocr(page, {'text': chinese}, [], 'hash', {})
        self.assertEqual((page.page_kind, page.selected_source, page.selected_text), ('scan', 'ocr', chinese))
        self.assertFalse(any(b.source == 'text_layer' for b in page.blocks))
        self.assertEqual(next(s.value for s in page.quality_signals if s.code == 'text_layer_unusable'),
                         'no_chinese_in_text_layer')

    def test_readable_text_layer_is_unchanged(self):
        with fitz.open() as doc:
            result = service.inspect_page(self._page(doc, 'Admission record 0123456789 ABCDEFGHIJ'), 1, 'test')
        self.assertNotEqual(result.page_kind, 'scan')
        self.assertIn('Admission record', result.selected_text)
        self.assertFalse(any(s.code == 'text_layer_unusable' for s in result.quality_signals))

if __name__ == '__main__':
    unittest.main()
