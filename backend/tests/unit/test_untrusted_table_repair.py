from tests.support import test_env  # noqa: F401 -- isolate DB/network before app imports
from copy import deepcopy
import hashlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import uuid
from unittest.mock import patch

import fitz
import psycopg
from psycopg.rows import dict_row

from app.services.document_failed_table_repair_service import table_repair_candidates
from app.services.document_parsed_content_service import _canonical_items
from tests.unit.test_document_structure_repair_service import _base_ir


def fixture():
    ir, raw, _ = _base_ir()
    ir['blocks'] = []
    item = raw['pages'][0]['items'][0]
    item['type'] = 'table'
    ir['tables'] = [{'table_id': 'untrusted', 'source_item_ids': [item['item_id']],
                     'page_no': 4, 'page_numbers': [4], 'bbox': item['bbox'],
                     'page_order_index': 22, 'structure_status': 'needs_human_review',
                     'matrix_status': 'untrusted', 'row_count': 2, 'column_count': 2,
                     'caption': [], 'footnote': []}]
    ir['table_cells'] = [dict(table_id='untrusted', cell_id=f'c{r}{c}', page_no=4,
                            row_index=r, column_index=c, rowspan=1, colspan=1, text=text, is_header=r==1,
                            text_hash="sha256:"+hashlib.sha256(text.encode()).hexdigest(),
                            locator=f"table:untrusted;row:{r};col:{c}", cell_value_state="source_value")
                         for r, row in enumerate([['对象', '数值'], ['甲', '20']], 1)
                         for c, text in enumerate(row, 1)]
    return ir, raw


class UntrustedTableRepairTests(unittest.TestCase):
    def test_candidate_uses_identified_matrix_without_mutating_parse(self):
        ir, raw = fixture()
        before = deepcopy((ir, raw))
        found = table_repair_candidates(document_ir=ir, structured_content=raw, raw_artifact_hash='raw')
        self.assertEqual(len(found), 1)
        candidate = found[0]
        self.assertEqual(candidate['repair_origin'], 'untrusted_table')
        self.assertEqual(candidate['raw_ocr_draft']['matrix'], [['对象', '数值'], ['甲', '20']])
        self.assertIsNone(candidate['repair_unavailable_reason'])
        self.assertEqual((ir, raw), before)
        items = _canonical_items(ir, raw_ocr_payload=raw, raw_artifact_hash='raw')
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['id'], 'untrusted')
        self.assertEqual(items[0]['structure_candidate'], candidate)

    def test_statuses_independently_offer_candidate_and_trusted_table_does_not(self):
        for structure, matrix in [('needs_human_review', 'limited'), ('structured', 'untrusted')]:
            ir, raw = fixture()
            ir['tables'][0].update(structure_status=structure, matrix_status=matrix)
            self.assertEqual(len(table_repair_candidates(document_ir=ir, structured_content=raw)), 1)
        ir['tables'][0].update(structure_status='structured', matrix_status='matrix_safe')
        self.assertEqual(table_repair_candidates(document_ir=ir, structured_content=raw), [])

    def test_three_by_eight_without_caption_prefills_and_unknown_slots_stay_unknown(self):
        ir,raw=fixture()
        ir['tables'][0].update(row_count=3,column_count=8)
        ir['table_cells']=[dict(table_id='untrusted',row_index=r,column_index=c,rowspan=1,colspan=1,text=f'{r}:{c}')
                           for r in range(1,4) for c in range(1,9)]
        candidate=table_repair_candidates(document_ir=ir,structured_content=raw)[0]
        self.assertEqual(candidate['raw_ocr_draft']['caption'],[])
        self.assertEqual(len(candidate['raw_ocr_draft']['matrix']),3)
        self.assertEqual(candidate['raw_ocr_draft']['matrix'][2][7],'3:8')
        ir['table_cells'].pop()
        self.assertIsNone(table_repair_candidates(document_ir=ir,structured_content=raw)[0]['raw_ocr_draft'])

    def test_missing_or_ambiguous_location_blocks_repair(self):
        for change in ['bbox', 'page', 'duplicate', 'continuation', 'missing_raw']:
            ir, raw = fixture()
            if change == 'bbox': raw['pages'][0]['items'][0]['bbox'] = None
            if change == 'page': ir['tables'][0]['page_no'] = 6
            if change == 'duplicate': raw['pages'][0]['items'] *= 2
            if change == 'continuation': ir['tables'][0]['source_item_ids'].append('second')
            if change == 'missing_raw': raw = None
            candidate = table_repair_candidates(document_ir=ir, structured_content=raw)[0]
            self.assertTrue(candidate['repair_unavailable_reason'], change)


class UntrustedTableRepairPGTests(unittest.TestCase):
    def setUp(self):
        from app.core.database import dumps_json
        from app.services.document_distillation_ir_service import rebuild_document_ir_derived_fields
        from app.services.document_ir_repository_service import persist_document_ir
        from app.services.document_parse_orchestrator_service import persist_document_ir_rows
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.storage_patch = patch.dict(os.environ, DOCUMENT_IR_STORAGE_ROOT=str(Path(self.tmp.name) / 'ir'))
        self.storage_patch.start()
        self.addCleanup(self.storage_patch.stop)
        self.path = Path(self.tmp.name) / 'source.pdf'
        pdf = fitz.open()
        for _ in range(4): pdf.new_page()
        pdf[-1].insert_text((80, 500), 'Object Value A 20')
        pdf.save(self.path); pdf.close()
        self.conn = psycopg.connect(os.environ['TEST_PG_DSN'], row_factory=dict_row)
        self.addCleanup(self.conn.close)
        self.addCleanup(self.conn.rollback)
        self.doc, self.file, self.parse = ['untrusted_' + uuid.uuid4().hex for _ in range(3)]
        self.ir, self.raw = fixture()
        self.ir.update(source_document_id=self.doc, parse_run_id=self.parse,
                       source_file_sha256=hashlib.sha256(self.path.read_bytes()).hexdigest())
        rebuild_document_ir_derived_fields(self.ir)
        self.before = deepcopy(self.ir)
        persisted = persist_document_ir(source_document_id=self.doc, parse_run_id=self.parse,
            projection_write_token='base', manifest={}, source_packet={}, document_ir=self.ir, raw_ocr_payload=self.raw)
        self.raw_hash = persisted['raw_artifact_hash']
        self.conn.execute("INSERT INTO documents(document_id,owner_kind,created_at) VALUES(%s,'knowledge','now')", (self.doc,))
        self.conn.execute("INSERT INTO files(file_id,original_name,file_sha256,file_size_bytes,created_at,storage_key) VALUES(%s,'fixture.pdf',%s,1,'now','fixtures/untrusted.pdf')", (self.file,self.ir['source_file_sha256']))
        self.insert_parse(self.parse, self.ir, persisted)
        self.conn.execute("""INSERT INTO kb_documents(doc_id,doc_title,doc_type,source_file_id,upload_status,parse_status,index_status,created_at,active_parse_run_id)
            VALUES(%s,'fixture','pdf',%s,'success','success','success','now',%s)""",(self.doc,self.file,self.parse))
        self.row = dict(doc_id=self.doc, file_id=self.file, source_file_id=self.file,
                        file_sha256=self.ir['source_file_sha256'], active_parse_run_id=self.parse)
        persist_document_ir_rows(self.conn, parse_run_id=self.parse, document_ir=self.ir, coverage_ledger={})

    def insert_parse(self, parse, ir, persisted):
        from app.core.database import dumps_json
        self.conn.execute("""INSERT INTO document_parse_runs(parse_run_id,source_document_id,source_file_id,source_file_sha256,
            parse_strategy,parse_status,created_by,created_at,updated_at,document_ir_hash,raw_artifact_hash,artifact_paths_json)
            VALUES(%s,%s,%s,%s,'mineru_table_first','success','owner','now','now',%s,%s,%s)""",
            (parse,self.doc,self.file,ir['source_file_sha256'],ir['ir_hash'],persisted['raw_artifact_hash'],dumps_json(persisted['artifact_paths'])))

    def candidate(self):
        from app.services.document_parsed_content_service import get_structure_candidate
        return get_structure_candidate(self.conn,self.row,source_item_id='mineru_p4_i22')

    def create(self, supplied):
        from app.services.document_structure_repair_service import create_table_structure_repair
        candidate = self.candidate()
        with patch('app.services.document_structure_repair_service.contract.unified_ingest_mode',return_value='active'), \
             patch('app.services.document_structure_repair_service.require_local_path',return_value=self.path), \
             patch('app.services.kb_service.enqueue_canonical_ingest') as enqueue:
            result = create_table_structure_repair(self.conn,self.row,source_item_id=candidate['source_item_id'],
                expected_parse_run_id=self.parse,expected_document_ir_hash=self.ir['ir_hash'],
                expected_raw_artifact_hash=self.raw_hash,expected_candidate_hash=candidate['candidate_hash'],
                payload=dict(matrix=[['对象','数值'],['甲','21']],caption=[],footnote=[]),
                created_by='owner',image_confirmation_receipt=supplied)
            enqueue.assert_called_once()
            self.assertEqual(enqueue.call_args.kwargs['structure_repair_id'],result['repair_id'])
        return result

    def test_confirmed_repair_audit_new_version_old_version_and_projection(self):
        from app.core.database import loads_json
        from app.services.document_parsed_content_service import render_pdf_bbox_crop, list_parsed_content
        from app.services.document_structure_repair_service import build_repaired_ir_bundle
        from app.services.document_ir_repository_service import persist_document_ir, load_document_ir
        from app.services.document_parse_orchestrator_service import persist_document_ir_rows
        from app.services.document_structure_annotation_service import build_document_structure_annotation
        from app.services.document_retrieval_projection_service import build_document_retrieval_projection_v3, validate_document_retrieval_projection_v3
        def project(ir,parse):
            ann=build_document_structure_annotation(ir,source_document_id=self.doc,parse_run_id=parse,annotation_id='ann-'+parse)
            projection=build_document_retrieval_projection_v3(ir,ann,source_document_id=self.doc,parse_run_id=parse,
                projection_id='proj-'+parse,embedding_identity={'model':'offline','revision':'test','dimension':8})
            validate_document_retrieval_projection_v3(projection,document_ir=ir,structure_annotation=ann)
            return projection
        base_projection=project(self.ir,self.parse)
        self.candidate()
        self.assertEqual(project(self.ir,self.parse),base_projection)
        self.assertFalse(any('21' in c['evidence_text'] for c in base_projection['chunks']))
        content=list_parsed_content(self.conn,self.row,limit=1)
        self.assertEqual(content['review_items'][0]['id'],'untrusted')
        self.assertEqual(content['items'][0]['structure_candidate']['repair_origin'],'untrusted_table')
        _, asset_hash=render_pdf_bbox_crop(self.path,page_no=4,bbox=[0,0,1000,1000],bbox_space='mineru_normalized_1000')
        result=self.create({'contract_version':'table-image-confirmation/v1','page_asset_hash':asset_hash})
        audit=self.conn.execute('SELECT * FROM document_structure_repairs WHERE repair_id=%s',(result['repair_id'],)).fetchone()
        self.assertEqual(audit['created_by'],'owner')
        proof=loads_json(audit['source_span_receipts_json'],[])[0]
        self.assertEqual(proof['page_asset_hash'],asset_hash)
        new_parse='repaired_'+uuid.uuid4().hex
        with patch('app.services.document_structure_repair_service.require_local_path',return_value=self.path):
            bundle=build_repaired_ir_bundle(self.conn,repair_id=result['repair_id'],document=self.row,new_parse_run_id=new_parse)
        new_ir=bundle['document_ir']
        self.assertEqual(len(new_ir['tables']),1)
        self.assertNotEqual(new_ir['tables'][0]['table_id'],'untrusted')
        self.assertEqual(new_ir['tables'][0]['matrix_status'],'matrix_safe')
        self.assertTrue(any(c['text']=='21' for c in new_ir['table_cells']))
        self.assertEqual(self.ir,self.before)
        new_projection=project(new_ir,new_parse)
        self.assertTrue(new_projection['chunks'])
        persisted=persist_document_ir(source_document_id=self.doc,parse_run_id=new_parse,projection_write_token='new',
            manifest=bundle['manifest'],source_packet=bundle['source_packet'],document_ir=new_ir,raw_ocr_payload=bundle['raw_ocr_payload'])
        self.insert_parse(new_parse,new_ir,persisted)
        persist_document_ir_rows(self.conn,parse_run_id=new_parse,document_ir=new_ir,coverage_ledger=bundle['coverage_ledger'])
        self.assertEqual(load_document_ir(self.conn,self.parse)['document_ir'],self.before)
        self.assertEqual(load_document_ir(self.conn,new_parse)['document_ir']['ir_hash'],new_ir['ir_hash'])
        self.assertEqual(self.conn.execute('SELECT active_parse_run_id FROM kb_documents WHERE doc_id=%s',(self.doc,)).fetchone()['active_parse_run_id'],self.parse)
        self.assertEqual(self.conn.execute('SELECT count(*) AS n FROM document_tables WHERE parse_run_id = ANY(%s)',([self.parse,new_parse],)).fetchone()['n'],2)

    def test_image_confirmation_required_before_audit_or_enqueue(self):
        from app.services.document_structure_repair_service import DocumentStructureRepairError
        for supplied in [None, {'contract_version':'table-image-confirmation/v1','page_asset_hash':'wrong'}]:
            with self.assertRaises(DocumentStructureRepairError): self.create(supplied)
        self.assertEqual(self.conn.execute('SELECT count(*) AS n FROM document_structure_repairs WHERE source_document_id=%s',(self.doc,)).fetchone()['n'],0)

    def test_missing_location_rejected_before_repair_persistence(self):
        from app.core.database import dumps_json
        from app.services.document_ir_repository_service import persist_document_ir
        from app.services.document_parsed_content_service import ParsedContentError
        self.raw['pages'][0]['items'][0]['bbox']=None
        persisted=persist_document_ir(source_document_id=self.doc,parse_run_id=self.parse,projection_write_token='missing-location',
            manifest={},source_packet={},document_ir=self.ir,raw_ocr_payload=self.raw)
        self.conn.execute('UPDATE document_parse_runs SET raw_artifact_hash=%s,artifact_paths_json=%s WHERE parse_run_id=%s',
            (persisted['raw_artifact_hash'],dumps_json(persisted['artifact_paths']),self.parse))
        with self.assertRaisesRegex(ParsedContentError,'untrusted_table_location_unavailable'):
            self.create(None)
        self.assertEqual(self.conn.execute('SELECT count(*) AS n FROM document_structure_repairs WHERE source_document_id=%s',(self.doc,)).fetchone()['n'],0)


class UntrustedTableFrontendTests(unittest.TestCase):
    def test_dom_regressions(self):
        import subprocess
        frontend=Path(__file__).resolve().parents[3]/'frontend'
        deps=Path(os.environ.get('FRONTEND_TEST_NODE_MODULES') or frontend/'node_modules')
        for name in ('untrustedTable','failedTable','structureRepair'):
            result=subprocess.run([str(deps/'.bin/tsx'),f'src/components/library/DocumentParsedContentDrawer.{name}.dom.test.tsx'],
                cwd=frontend,env=dict(os.environ,NODE_PATH=str(deps)),capture_output=True,text=True,timeout=30)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)


if __name__ == '__main__':
    unittest.main()
