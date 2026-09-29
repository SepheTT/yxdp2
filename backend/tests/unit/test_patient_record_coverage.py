"""Coverage hint regression: real pixels + stored units, with explicit negatives."""
from tests.support import test_env  # noqa: F401
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch
import cv2
import numpy as np

from app.services.patient_record_coverage import coverage_signal, apply_coverage_grade, _ink, _table_rows, REASON

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location('coverage_calibration', ROOT/'tasks/patient-record-platform/evidence/m2-coverage-hint/calibrate.py')
fixtures = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixtures)


class CoverageTests(unittest.TestCase):
    def test_real_pages(self):
        nursing_negatives = (67, 74, 82, 85, 86, 91, 108, 110)
        pages = fixtures.PAGES + [('s3', n, False) for n in nursing_negatives]
        for sample,n,expected in pages:
            with self.subTest(sample=sample,page=n):
                image, transcript = fixtures.inputs(sample,n)
                signal = coverage_signal(image,transcript)
                self.assertEqual(signal['triggered'], bool(expected))
                self.assertTrue(signal['affects_grade'])
                if expected:
                    self.assertTrue(signal['value']['regions'])

    def test_real_ruled_nursing_form_counts_writing_in_its_direction(self):
        from app.services.patient_record_coverage import _box, _row_count
        image, transcript = fixtures.inputs('s3', 67)
        mask = _ink(image)
        h, w = mask.shape
        table = next(b for b in transcript['blocks'] if b.get('source') == 'ocr' and b.get('type') == 'table')
        x, y, right, bottom = _box(table, transcript['geometry'], w, h)
        ruled = mask[y:bottom, x:right]
        self.assertGreater(_row_count(ruled), 20)
        rows, sideways = _table_rows(ruled)
        self.assertLessEqual(rows, 15)
        self.assertTrue(sideways)
        self.assertFalse(coverage_signal(image, transcript)['triggered'])

    def test_empty_grid_rows_do_not_count_as_writing(self):
        image = np.full((1400, 1000, 3), 255, np.uint8)
        for y in range(200, 1100, 30):
            cv2.line(image, (100, y), (900, y), (0, 0, 0), 1)
        for x in range(100, 901, 40):
            cv2.line(image, (x, 200), (x, 1070), (0, 0, 0), 1)
        self.assertEqual(_table_rows(_ink(image)[200:1100, 100:901])[0], 0)

    def test_grade_preserves_worse_and_deduplicates(self):
        signal = {'code':'uncovered_content','triggered':True}
        for before,after in [('较可靠','需核对'),('疑似空白','需核对'),('低可信度','低可信度'),('识别失败','识别失败')]:
            grade,reasons,signals = apply_coverage_grade(before, [], [], signal)
            self.assertEqual(grade,after)
            self.assertEqual(apply_coverage_grade(grade,reasons,signals,signal),(grade,reasons,signals))
            self.assertEqual(reasons,[REASON])

    def test_outside_blocks_and_nonselected_source(self):
        image = np.full((1400,1000,3),255,np.uint8)
        for row in range(6):
            cv2.putText(image,'MISSING CONTENT 123456',(150,300+row*35),cv2.FONT_HERSHEY_SIMPLEX,.8,(0,0,0),2)
        transcript={'geometry':{'display_width':1000,'display_height':1400},'selected_source':'ocr',
                    'blocks':[{'source':'text_layer','text':'watermark','visual_bbox':[0,0,1000,1400]}]}
        self.assertTrue(coverage_signal(image,transcript)['triggered'])
        transcript['blocks'][0]['source']='ocr'
        self.assertFalse(coverage_signal(image,transcript)['triggered'])

    def test_lines_watermarks_signature_and_colored_stamp(self):
        image = np.full((1400,1000,3),255,np.uint8)
        for y in range(200,1000,30):cv2.line(image,(50,y),(950,y),(0,0,0),1)
        for x in range(100,900,50):cv2.line(image,(x,200),(x,1000),(0,0,0),1)
        for y in range(300,900,35):cv2.putText(image,'watermark',(200,y),0,1,(180,180,180),2)
        cv2.putText(image,'Signature',(600,1100),0,.5,(0,0,0),1)
        cv2.circle(image,(600,100),50,(20,20,200),3)
        self.assertFalse(coverage_signal(image,{'geometry':{'display_width':1000,'display_height':1400},'blocks':[]})['triggered'])

    def test_parser_integration_uses_rendered_original(self):
        import fitz
        from app.services.patient_record_pages import _assess_coverage, PageResult, Geometry, DocumentResult
        with fitz.open() as pdf:
            p=pdf.new_page(width=1000,height=1400)
            for row in range(6):p.insert_text((150,300+row*35),'MISSING CONTENT 123456',fontsize=25)
            g=Geometry(1000,1400,1000,1400,0,[1,0,0,1,0,0],[1,0,0,1,0,0],[1,0,0,-1,0,1400],[0,0,1000,1400],[0,0,1000,1400])
            result=DocumentResult('hash',1,[PageResult(1,'hash',g)])
            _assess_coverage(pdf,result)
            self.assertEqual(result.pages[0].quality_grade,'需核对')
            self.assertIn(REASON,result.pages[0].quality_reasons)

class CoverageBackfillTests(unittest.TestCase):
    def test_transactional_backfill_dry_run_idempotency_and_hash_guard(self):
        import json
        import os
        import tempfile
        import fitz
        import psycopg
        from psycopg.rows import dict_row
        from app.services.patient_record_coverage_backfill import backfill, _hash
        from app.api.v1.patient_records import _page_view
        with tempfile.TemporaryDirectory() as temp, psycopg.connect(os.environ['TEST_PG_DSN'],row_factory=dict_row) as conn:
            pdf_path=Path(temp)/'source.pdf'
            with fitz.open() as pdf:
                p=pdf.new_page(width=1000,height=1400)
                for row in range(6):p.insert_text((150,300+row*35),'MISSING CONTENT 123456',fontsize=25)
                pdf.save(pdf_path)
            transcript={'page_no':1,'file_hash':_hash(pdf_path),'geometry':{'display_width':1000,'display_height':1400},'blocks':[]}
            artifact=Path(temp)/'page.json'; artifact.write_text(json.dumps(transcript))
            conn.execute('CREATE TEMP TABLE document_parse_runs AS SELECT * FROM document_parse_runs WITH NO DATA')
            conn.execute('CREATE TEMP TABLE document_parse_pages AS SELECT * FROM document_parse_pages WITH NO DATA')
            conn.execute("INSERT INTO document_parse_runs(parse_run_id,source_file_sha256,parse_strategy) VALUES('coverage-test',%s,'complete_transcription')",(_hash(pdf_path),))
            conn.execute("""INSERT INTO document_parse_pages(parse_run_id,page_no,status,quality_grade,quality_reasons_json,
                quality_signals_json,artifact_path,artifact_sha256,geometry_json,attempts) VALUES
                ('coverage-test',1,'success','较可靠','[]','[]',%s,%s,%s,1)""",(str(artifact),_hash(artifact),json.dumps(transcript['geometry'])))
            def row():return conn.execute("SELECT * FROM document_parse_pages WHERE parse_run_id='coverage-test'").fetchone()
            self.assertTrue(backfill(conn,'coverage-test',pdf_path)['pages'][0]['triggered'])
            self.assertEqual(row()['quality_grade'],'较可靠')
            with patch('app.services.patient_record_coverage_backfill.coverage_signal', side_effect=ValueError('detection failed')):
                with self.assertRaises(ValueError):backfill(conn,'coverage-test',pdf_path,apply=True)
            self.assertEqual(row()['quality_grade'],'较可靠')
            backfill(conn,'coverage-test',pdf_path,apply=True)
            view=_page_view(row())
            self.assertEqual(view['quality_grade'],'需核对')
            self.assertTrue(view['quality_signals'][0]['value']['regions'])
            self.assertEqual(row()['artifact_sha256'],_hash(artifact))
            self.assertEqual(backfill(conn,'coverage-test',pdf_path,apply=True)['pages'][0]['skipped'],'already_assessed')
            conn.execute("UPDATE document_parse_pages SET quality_signals_json='[]'")
            artifact.write_text('{}')
            with self.assertRaisesRegex(ValueError,'HASH_MISMATCH'):backfill(conn,'coverage-test',pdf_path,apply=True)
            conn.rollback()
