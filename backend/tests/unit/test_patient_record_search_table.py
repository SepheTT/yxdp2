"""M3 reading search and table crop contracts; replayed PDFs only."""
from tests.support import test_env  # noqa: F401
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

import fitz
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.v1 import patient_records as api
from app.services import patient_record_search as search
from app.services.patient_record_processing import content_units
from app.services.patient_record_reading import page_reading_view
from tests.unit import test_patient_record_reading as reading_tests


class SearchTableTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        reading_tests.PatientRecordReadingTests.setUpClass()

    def test_substring_middle_and_real_replay_units(self):
        for sample, page, term in ((1, 28, '甲泼尼龙'), (3, 40, '哌拉西林')):
            replay = reading_tests.PatientRecordReadingTests.replays[sample, page]
            units = page_reading_view(asdict(replay), content_units(replay))['units']
            hits = search.find_matches(units, term)
            self.assertTrue(hits, (sample, page, term))
            self.assertEqual(len(hits), 1 if sample == 1 else 2)
        units = [{'unit_id':'u', 'page_no':1, 'unit_type':'paragraph',
                  'full_text':'注射用哌拉西林钠他唑巴坦钠', 'coordinates':{'can_highlight':True}}]
        self.assertEqual(len(search.find_matches(units, '他唑巴坦')), 1)
        self.assertEqual(search.find_matches(units, '根本不存在'), [])
        units[0]['full_text'] = 'aaaa'
        self.assertEqual([hit['match_start'] for hit in search.find_matches(units, 'aa')], [0,1,2])

    def test_table_cells_tags_watermark_quality_and_completeness(self):
        page = {'unit_id':'table', 'page_no':1, 'unit_type':'table', 'full_text':'',
                'table_ref':{'raw_structure':{'html':'<table><tr><td>血红蛋白</td><td>102</td></tr></table>'}},
                'coordinates':{'can_highlight':False}}
        self.assertEqual(len(search.find_matches([page], '血红蛋白')), 1)
        self.assertEqual(search.find_matches([page], 'table'), [])
        self.assertEqual(search.find_matches([page], 'td'), [])
        page['full_text'] = page['table_ref']['raw_structure']['html']
        self.assertEqual(search.find_matches([page], 'table'), [])
        self.assertEqual(search.find_matches([page], '水印'), [])
        self.assertEqual(len(search.find_matches([{'unit_id':'w','page_no':1,
            'unit_type':'paragraph','full_text':'水印'}], '水印')), 1)
        self.assertEqual(search.completeness([
            {'status':'success'}, {'status':'low_confidence'}, {'status':'failed'},
            {'status':'pending'}, {'status':'running'}], {'status':'waiting'}),
            {'failed_pages':1, 'processing_pages':2, 'directory_complete':False})

    def test_table_rows_merge_blank_unknown_and_defect(self):
        table = {'unit_type':'table', 'full_text':'原始文字', 'structure_defect':False,
                 'table_ref':{'raw_structure':{'html':'<table><tr><th colspan="2">项目</th></tr>'
                     '<tr><td></td><td>无法识别</td></tr></table>'}}}
        rows = search.table_rows(table)
        self.assertEqual(rows[0][0]['col_span'], 2)
        self.assertEqual(rows[1][0]['state'], 'blank')
        self.assertEqual(rows[1][1]['state'], 'unrecognized')
        table['structure_defect'] = True
        self.assertIsNone(search.table_rows(table))

    def test_api_permissions_version_binding_and_crop_bounds(self):
        app = FastAPI()
        app.include_router(api.router)
        app.dependency_overrides[api._reader] = lambda: object()
        app.dependency_overrides[api.get_db] = lambda: object()
        client = TestClient(app)
        with patch.object(api, '_parse_binding', side_effect=api.HTTPException(404, 'not found')):
            self.assertEqual(client.get('/patient-records/versions/other/search?q=甲').status_code, 404)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'sample.pdf'
            pdf = fitz.open(); pdf.new_page(width=200, height=300); pdf.save(path); pdf.close()
            version = {'version_id':'v', 'status':'active'}
            with patch.object(api, '_parse_binding', return_value=(version, {'parse_run_id':'r'})), \
                 patch.object(api, '_path', return_value=path), \
                 patch.object(api, '_page_content_data', return_value={'page':{'quality_grade':'低可信度'},
                     'units':[{'unit_id':'u','page_no':1,'order_index':0,'unit_type':'table',
                               'full_text':'注射用哌拉西林钠他唑巴坦钠',
                               'coordinates':{'can_highlight':True,'visual_bbox':[10,20,100,80],
                                   'geometry':{'display_width':200,'display_height':300}}}],
                     'other_text':[{'unit_id':'watermark','page_no':1,'order_index':1,
                         'unit_type':'paragraph','full_text':'水印824','coordinates':None}]}), \
                 patch('app.services.patient_record_processing.page_rows', return_value=[
                     {'page_no':1,'status':'low_confidence'}, {'page_no':2,'status':'failed'}]), \
                 patch('app.services.patient_record_structure_storage.directory', return_value={
                     'items':[{'document_id':'doc','document_type':'医嘱单','start_page':1,
                               'end_page':1,'unit_ids':['u']}],
                     'document_structure':{'status':'complete'}}):
                result = client.get('/patient-records/versions/v/search?q=他唑巴坦').json()['data']
                self.assertEqual(result['total'], 1)
                self.assertEqual(result['items'][0]['document']['document_id'], 'doc')
                self.assertEqual(result['items'][0]['quality_grade'], '低可信度')
                self.assertEqual(result['completeness']['failed_pages'], 1)
                self.assertEqual(client.get('/patient-records/versions/v/search?q=不存在').json()['data']['total'], 0)
                self.assertEqual(client.get('/patient-records/versions/v/search?q=水印').json()['data']['total'], 0)
                self.assertEqual(client.get('/patient-records/versions/v/search', params={
                    'q':'水印', 'include_other_text':'true'}).json()['data']['total'], 1)
                good = client.get('/patient-records/versions/v/pages/1/crop.png', params={'unit_id':'u'})
                self.assertEqual(good.status_code, 200, good.text if good.status_code != 200 else '')
                self.assertEqual(good.headers['content-type'], 'image/png')
                self.assertEqual(client.get('/patient-records/versions/v/pages/1/crop.png',
                    params={'unit_id':'another'}).status_code, 422)
                self.assertEqual(client.get('/patient-records/versions/v/pages/2/crop.png',
                    params={'unit_id':'u'}).status_code, 422)
                for box in ('-1,0,10,10', '1,1,300,10', '1,1,1,10'):
                    self.assertEqual(client.get('/patient-records/versions/v/pages/1/crop.png',
                        params={'unit_id':'u','bbox':box}).status_code, 422)
                bad = {'units':[{'unit_id':'u','page_no':1,'unit_type':'table',
                    'coordinates':{'can_highlight':True,'visual_bbox':[10,20,300,80],
                        'geometry':{'display_width':200,'display_height':300}}}]}
                with patch.object(api, '_page_content_data', return_value=bad):
                    self.assertEqual(client.get('/patient-records/versions/v/pages/1/crop.png',
                        params={'unit_id':'u'}).status_code, 422)
