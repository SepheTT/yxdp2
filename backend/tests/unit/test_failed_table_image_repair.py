from copy import deepcopy
import unittest
from app.services.document_failed_table_repair_service import failed_table_candidates
from app.services import document_table_page_safety_service as safety
from app.services.document_distillation_scope import canonical_hash


def fixture():
    receipt = safety.build_table_page_safety_receipt(excluded_page_numbers=[1], checked_page_numbers=[1],
        checked_cell_count=2, minimum_similarity=0.1, threshold=0.9)
    ir = {'source_document_id': 'doc', 'source_file_sha256': 'sha-source', 'parse_run_id': 'parse',
          'ir_hash': 'sha-ir', 'tables': [], 'blocks': [], 'table_cells': [], 'table_rows': []}
    raw = {'schema_version': 'mineru_structured_content/v1', 'pages': [{'page_idx': 0, 'items': [
        {'item_id':'one','type':'table','bbox':[10,10,400,400],'content':{'text':'A 1'}},
        {'item_id':'two','type':'table','bbox':[10,500,400,900],'content':{'text':'B 2'}}]}]}
    return ir, raw, receipt


class FailedTableTests(unittest.TestCase):
    def test_unverified_ocr_draft_preserves_vertical_spans_without_serving(self):
        from app.services.document_failed_table_repair_service import _raw_ocr_draft
        content = {'html': '<table><tr><td>Object</td><td>Value</td></tr>'
                   '<tr><td rowspan="2">A</td><td>1</td></tr><tr><td>2</td></tr></table>',
                   'caption': ['Original title'], 'footnote': ['Original note']}
        draft = _raw_ocr_draft(content)
        self.assertEqual(draft['draft_origin'], 'mineru_raw_unverified')
        self.assertEqual(draft['matrix'], [['Object','Value'],['A','1'],['^','2']])
        self.assertEqual(draft['footnote'], ['Original note'])
        content['html'] = content['html'].replace('rowspan="2"', 'colspan="2"')
        self.assertIsNone(_raw_ocr_draft(content))
        content['html'] = '<table><tr><td>Object</td><td>Value</td></tr><tr><td>A</td></tr></table>'
        self.assertIsNone(_raw_ocr_draft(content))

    def test_candidates_are_separate_from_serving_ir(self):
        ir, raw, receipt = fixture()
        before = deepcopy((ir, raw, receipt))
        found = failed_table_candidates(document_ir=ir, structured_content=raw, raw_artifact_hash='raw', table_page_safety=receipt)
        self.assertEqual([v['source_item_id'] for v in found], ['one', 'two'])
        self.assertTrue(all(v['repair_origin']=='failed_table' for v in found))
        self.assertEqual((ir,raw,receipt), before)
        other = deepcopy(ir); other['source_file_sha256']='other'
        self.assertNotEqual(found[0]['candidate_hash'], failed_table_candidates(document_ir=other, structured_content=raw, raw_artifact_hash='raw', table_page_safety=receipt)[0]['candidate_hash'])

    def test_bad_geometry_and_duplicate_identity_stay_visible_but_unrepairable(self):
        ir, raw, receipt = fixture()
        raw['pages'][0]['items'][0]['bbox']=None
        candidates = failed_table_candidates(document_ir=ir, structured_content=raw, raw_artifact_hash='raw', table_page_safety=receipt)
        self.assertEqual(candidates[0]['repair_unavailable_reason'],'failed_table_bbox_unavailable')
        raw['pages'][0]['items'][1]['item_id']='one'
        candidates = failed_table_candidates(document_ir=ir, structured_content=raw, raw_artifact_hash='raw', table_page_safety=receipt)
        self.assertTrue(all(v['repair_unavailable_reason']=='failed_table_identity_ambiguous' for v in candidates))

    def test_confirmed_permission_binds_rows_cells_and_table_not_entire_page(self):
        ir, _, receipt = fixture()
        ir['tables']=[{'table_id':'a','page_no':1,'page_numbers':[1], 'source_item_id':'one','repair_hash':'repair'},
                      {'table_id':'b','page_no':1,'page_numbers':[1]}]
        ir['table_cells']=[{'table_id':'a','cell_id':'c','page_no':1,'text':'original'}]
        ir['table_rows']=[{'table_id':'a','row_id':'r','page_no':1,'row_index':1,'cell_ids':['c']}]
        signed = safety.allow_confirmed_table(receipt, ir, 'a')
        self.assertEqual([t['table_id'] for t in safety.filter_document_ir_for_table_page_safety(ir,signed)['tables']],['a'])
        self.assertEqual(signed['excluded_page_numbers'],[1])
        for field,value in [('cell_ids',['other']),('row_index',7),('page_no',2)]:
            bad = deepcopy(ir); bad['table_rows'][0][field]=value
            self.assertEqual(safety.filter_document_ir_for_table_page_safety(bad,signed)['tables'],[])
        bad=deepcopy(ir); bad['table_cells'][0]['text']='edited'
        self.assertEqual(safety.filter_document_ir_for_table_page_safety(bad,signed)['tables'],[])
        bad=deepcopy(ir); bad['tables'][0]['footnote']=['new']
        self.assertEqual(safety.filter_document_ir_for_table_page_safety(bad,signed)['tables'],[])


class ImageConfirmationTests(unittest.TestCase):
    def test_full_page_confirmation_binds_final_payload_and_rejects_changed_image(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        import hashlib
        import fitz
        from app.services.document_failed_table_repair_service import image_confirmation, IMAGE_CONFIRMATION_VERSION
        from app.services.document_parsed_content_service import render_pdf_bbox_crop
        with TemporaryDirectory() as folder:
            path=Path(folder)/'source.pdf'
            doc=fitz.open(); page=doc.new_page(); page.insert_text((30,30),'Fixture: A < 20 units'); doc.save(path); doc.close()
            ir,raw,receipt=fixture(); ir['source_file_sha256']=hashlib.sha256(path.read_bytes()).hexdigest()
            c=failed_table_candidates(document_ir=ir,structured_content=raw,raw_artifact_hash='raw',table_page_safety=receipt)[0]
            _,h=render_pdf_bbox_crop(path,page_no=1,bbox=[0,0,1000,1000],bbox_space='mineru_normalized_1000')
            supplied={'contract_version':IMAGE_CONFIRMATION_VERSION,'page_asset_hash':h}
            payload={'matrix':[['Object','Limit'],['A','<20']], 'caption':[], 'footnote':['Only fixture']}
            proof=image_confirmation(source_path=path,candidate=c,payload=payload,supplied=supplied,created_by='test-owner')
            self.assertEqual(proof['payload_hash'],canonical_hash(payload))
            for bad in [None,{},dict(supplied,page_asset_hash='wrong')]:
                with self.assertRaises(ValueError): image_confirmation(source_path=path,candidate=c,payload=payload,supplied=bad,created_by='test-owner')
            path.write_bytes(path.read_bytes()+b'\nchanged')
            with self.assertRaisesRegex(ValueError,'source_file_changed'):
                image_confirmation(source_path=path,candidate=c,payload=payload,supplied=supplied,created_by='test-owner')

    def test_failed_candidates_display_without_canonical_text_blocks(self):
        from app.services.document_parsed_content_service import _canonical_items
        ir,raw,receipt=fixture()
        items=_canonical_items(ir,raw_ocr_payload=raw,raw_artifact_hash='raw',table_page_safety=receipt)
        self.assertEqual(len(items),2)
        self.assertTrue(all(x['kind']=='table' and x['source_kind']=='failed_table_candidate' for x in items))
        self.assertEqual(ir['blocks'],[])

    def test_shadow_never_promotes_failed_tables_even_when_text_matches(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from app.services.document_visual_structure_service import prepare_failed_table_suggestions
        ir,raw,receipt=fixture()
        settings=SimpleNamespace(knowledge_document_visual_mode='active',knowledge_document_visual_policy='external_authorized')
        callback=[]
        with patch('app.services.document_visual_structure_service.get_settings',return_value=settings), \
             patch('app.services.document_visual_structure_service._resolve_visual_route',return_value=object()), \
             patch('app.services.document_visual_structure_service.render_pdf_bbox_crop',return_value=(b'png','sha256:asset')), \
             patch('app.services.document_visual_structure_service.extract_visual_table',return_value=({'cells':[{'text':'A 1'}]}, {'validation':{'valid':True,'key_tokens':[]}})) as model:
            result=prepare_failed_table_suggestions(None,source_path='fixture',source_document_id='doc',document_ir=ir,
                raw_ocr_payload=raw,table_page_safety=receipt,progress_callback=lambda:callback.append(1))
        self.assertEqual(model.call_count,2)
        self.assertEqual([x['status'] for x in result['table_candidates']],['review_required','review_required'])
        self.assertEqual(ir['tables'],[])
        self.assertEqual(result['figures'],[])
        self.assertEqual(len(callback),4)

    def test_lease_fence_exception_not_swallowed(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from app.services.document_visual_structure_service import prepare_failed_table_suggestions
        ir,raw,receipt=fixture()
        settings=SimpleNamespace(knowledge_document_visual_mode='active',knowledge_document_visual_policy='external_authorized')
        def fence(): raise RuntimeError('lease lost')
        with patch('app.services.document_visual_structure_service.get_settings',return_value=settings), \
             patch('app.services.document_visual_structure_service._resolve_visual_route',return_value=object()), \
             self.assertRaisesRegex(RuntimeError,'lease lost'):
            prepare_failed_table_suggestions(None,source_path='fixture',source_document_id='doc',document_ir=ir,
                raw_ocr_payload=raw,table_page_safety=receipt,progress_callback=fence)

class StateAndScopeTests(unittest.TestCase):
    def test_all_failed_tables_never_report_closed_source_boundaries(self):
        from unittest.mock import patch
        from app.services.document_parsed_content_service import get_document_structure
        ir,raw,receipt=fixture()
        snapshot={'row':{'source_document_id':'doc','parse_run_id':'parse','annotation_id':'ann','projection_id':'proj'},
            'document_ir':ir,'raw_ocr_payload':raw,'raw_artifact_hash':'raw',
            'annotation':{'structure_nodes':[],'unit_annotations':[]},
            'projection':{'chunks':[],'unit_coverage':[],'stats':{'table_page_safety':receipt}}}
        with patch('app.services.document_parsed_content_service.load_active_structural_snapshot',return_value=snapshot):
            result=get_document_structure(None,{'doc_id':'doc'})
        self.assertEqual(result['evidence_state'],'partial_with_limits')
        self.assertEqual(result['metrics']['suspected_table_candidate_count'],2)

    def test_off_switch_never_resolves_model(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from app.services.document_visual_structure_service import prepare_failed_table_suggestions
        ir,raw,receipt=fixture()
        settings=SimpleNamespace(knowledge_document_visual_mode='active',knowledge_document_visual_policy='external_authorized',knowledge_document_table_candidate_isolation_mode='off')
        with patch('app.services.document_visual_structure_service.get_settings',return_value=settings), patch('app.services.document_visual_structure_service._resolve_visual_route') as route:
            result=prepare_failed_table_suggestions(None,source_path='unused',source_document_id='doc',document_ir=ir,raw_ocr_payload=raw,table_page_safety=receipt)
        self.assertIsNone(result);route.assert_not_called()


if __name__ == "__main__":
    unittest.main()
