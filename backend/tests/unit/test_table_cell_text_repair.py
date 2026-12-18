"""Frozen, synthetic non-medical matrix and signed cell-review regression inputs."""
from copy import deepcopy
from io import BytesIO
from pathlib import Path
import hashlib
import json
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from PIL import Image, ImageDraw
from app.core.database import dumps_json
from app.services import document_local_table_repair as local
from app.services import document_table_cell_text_repair as cell_text
from app.services import document_table_cell_readback as readback
from app.services.document_distillation_scope import sha256_uri
from app.services.document_structure_repair_service import DocumentStructureRepairError
from app.services.document_structure_contract import apply_table_matrix_contract, expand_table_slot_map
from app.services.document_distillation_ir_service import IR_SCHEMA_VERSION, rebuild_document_ir_derived_fields
from app.services.document_mineru_ir_service import (assign_table_header_paths, PDF_BBOX_TEXT_ALIGNMENT_VERSION, SOURCE_FRAGMENT_REPAIR_VERSION, PDF_READING_ORDER_VERSION)
from app.services.document_retrieval_projection_service import build_table_row_context, linearize_table_row
from app.services.document_page_repair_checked_text import MODEL
from backend.tests.unit.test_document_local_table_repair import baseline, digest, edit_grid, ir_base, payload
from backend.tests.unit import test_document_local_table_repair as legacy
from scripts.ops import kb_package


def fixture(*, bbox=True, two_tables=False):
    # Column header (1,2) spans two columns, row header (2,1) spans two
    # rows, and (4,1) is a non-header row name. Repeated strings are deliberate.
    specs = [(1, 1, 1, 1, 'Category', True), (1, 2, 1, 2, 'Quantity m3', True), (1, 4, 1, 1, 'Amount', True),
             (2, 1, 2, 1, 'Quantity m3', True), (2, 2, 1, 1, 'Quantity m3', False), (2, 3, 1, 1, 'Quantity m3', False),
             (2, 4, 1, 1, '22', False), (3, 2, 1, 1, '33', False), (3, 3, 1, 1, '44', False),
             (3, 4, 1, 1, '55', False), (4, 1, 1, 1, 'Quantity m3', False), (4, 2, 1, 1, '66', False),
             (4, 3, 1, 1, '77', False), (4, 4, 1, 1, '88', False)]
    tables, cells = [], []
    for n in range(2 if two_tables else 1):
        offset = n * 450
        table_id = 'table' + str(n + 1)
        x, y = [100.0, 300.0, 500.0, 700.0, 900.0], [100.0 + offset + i * 100 for i in range(5)]
        table = dict(table_id=table_id,source_item_id='item'+str(n),page_no=2,page_numbers=[2],
                     bbox=[x[0],y[0],x[-1],y[-1]],bbox_space='mineru_normalized_1000',row_count=4,column_count=4,
                     matrix_source_version='v3',structure_status='structured', parser='mineru_structured_content',
                     page_order_index=n+1,order_index=n+1,caption=['Inventory'],footnote=[],table_asset_hash=digest(table_id))
        members = []
        for r,c,rs,cs,value,header in specs:
            text = value if n == 0 else 'Second ' + value
            cell_id = f'{table_id}-{r}-{c}'
            members.append(dict(table_id=table_id,cell_id=cell_id,page_no=2,row_index=r,column_index=c,rowspan=rs,colspan=cs,
                                is_header=header,text=text,text_hash=sha256_uri(text),cell_value_state='source_value',
                                bbox=[x[c-1],y[r-1],x[c+cs-1],y[r+rs-1]] if bbox else None,
                                bbox_space='mineru_normalized_1000',locator=cell_id))
        table['header_rows_json'] = assign_table_header_paths(members)
        apply_table_matrix_contract(table, members)
        tables.append(table); cells.extend(members)
    ir = {**ir_base(), 'schema_version': IR_SCHEMA_VERSION, 'source_file_sha256': 'a'*64, 'page_semantics':'physical_page',
          'parser_backend':'mineru', 'source_alignment_contract_version': PDF_BBOX_TEXT_ALIGNMENT_VERSION,
          'source_fragment_repair_version': SOURCE_FRAGMENT_REPAIR_VERSION, 'page_order_contract_version': PDF_READING_ORDER_VERSION, 'tables': tables, 'table_cells':cells, 'blocks':[]}
    return rebuild_document_ir_derived_fields(ir)


def png_bytes(image):
    stream = BytesIO(); image.save(stream, format='PNG'); return stream.getvalue()


def candidate_page(ir, targets, qwen_overrides=None):
    image = Image.new('RGB', (1000, 1000), 'white')
    draw = ImageDraw.Draw(image)
    markdown = []
    for table in ir['tables']:
        table_cells = [c for c in ir['table_cells'] if c['table_id']==table['table_id']]
        model = [['']*4 for _ in range(4)]
        for cell in table_cells:
            x0, y0, x1, y1 = table['bbox']
            grid = {'row_edges':[y0+100*i for i in range(5)], 'column_edges':[x0+200*i for i in range(5)]}
            box = cell_text._span_box(grid, cell)
            draw.rectangle(box, outline='black')
            target = cell['cell_id'] in targets
            text = cell['text'].replace('m3', 'm²') if target else cell['text']
            draw.text((box[0]+10, box[1]+10), text, fill='black')
            model[cell['row_index']-1][cell['column_index']-1] = (qwen_overrides or {}).get(cell['cell_id'],text)
        markdown.append('\n'.join('|'+'|'.join(r)+'|' for r in model))
    png = png_bytes(image)
    render = {'render_version':'fixture/v1','source_sha256':'a'*64,'page_no':2,'image_sha256':sha256_uri(png),
              'dpi':300,'zoom':1.0,'channel':'rgb','rotation':0,'cropbox':[0,0,1000,1000],
              'page_rect':[0,0,1000,1000],'width':1000,'height':1000}
    qwen = {**{k:render[k] for k in ('source_sha256','page_no','image_sha256')},'operation':'read',
            'prompt_sha256':digest('prompt'),'requested_model':MODEL,'responses':[{'part':'page','viewport':[0,0,1000,1000],
            'input_image_sha256':render['image_sha256'],'http_status':200,'finish_reason':'stop','returned_model':MODEL,
            'request_id':'fixture','output':'\n\n'.join(markdown)}]}
    ocr = {'status':'complete','render':render,'engine_version':'fixture','lines':[{'text':'Category','bbox':[110,110,180,120]}]}
    page = {'page_no':2,'render':render,'crop_algorithm_version':cell_text.CROP_VERSION,'qwen':qwen,'rapidocr':ocr,'tables':[]}
    for i, table in enumerate(ir['tables'],1):
        table_cells = [c for c in ir['table_cells'] if c['table_id']==table['table_id']]
        table_evidence = {'table_id':table['table_id'],'table_hash':local.table_hash(ir,table),'table_bbox':table['bbox'],
                          'table_crop_pixel_box':[int(n) for n in table['bbox']],
                          'table_crop_sha256':sha256_uri(png_bytes(image.crop(table['bbox']))),'cells':[]}
        x0,y0,x1,y1 = table['bbox']
        for cell in table_cells:
            if cell['cell_id'] not in targets: continue
            r,c,rs,cs = cell_text._positions(cell)
            grid = {'row_edges':[y0+100*j for j in range(5)], 'column_edges':[x0+200*j for j in range(5)],
                    'visible_boundaries':True,'row_index':r,'column_index':c,'rowspan':rs,'colspan':cs}
            grid['origin_box'] = cell_text._span_box(grid,cell)
            box = grid['origin_box']; ink = [box[0]+5,box[1]+5,box[0]+90,box[1]+30]
            def anchor(axis):
                ia, span, oa, os = ('row_index','rowspan','column_index','colspan') if axis=='row' else ('column_index','colspan','row_index','rowspan')
                source = next(s for s in table_cells if s['cell_id'] not in targets and s[ia] < cell[ia]+cell[span]
                              and cell[ia] < s[ia]+s[span] and not (s[oa]<cell[oa]+cell[os] and cell[oa]<s[oa]+s[os]))
                bound = cell_text._span_box(grid,source)
                return {**{k:source[k] for k in ('cell_id','row_index','column_index','rowspan','colspan')},'old_text':source['text'],
                        'bbox':[bound[0]+5,bound[1]+5,bound[0]+90,bound[1]+30]}
            old = cell['text']; new = old.replace('m3','m²')
            item = {**{k:cell[k] for k in ('cell_id','row_index','column_index','rowspan','colspan')},
                    'candidate_id':'candidate-'+cell['cell_id'],'old_text':old,'old_text_sha256':sha256_uri(old),
                    'cell_bbox':ink,'crop_pixel_box':[int(n) for n in ink],
                    'crop_sha256':sha256_uri(png_bytes(image.crop(ink))),
                    'ownership':{'row_anchors':[anchor('row')],'column_anchors':[anchor('column')],'observed_grid':grid},
                    'qwen_reading_ref':{'receipt_sha256':digest(qwen),'input_image_sha256':render['image_sha256'],'table_index':i,
                                        'row_index':r,'column_index':c,'text':(qwen_overrides or {}).get(cell['cell_id'],new),'bbox':ink},
                    'rapidocr_reading_ref':{'receipt_sha256':digest(ocr),'input_image_sha256':render['image_sha256'],
                                           'location':'unlocated','line_indices':[],'lines':[]}}
            table_evidence['cells'].append(item)
        if table_evidence['cells']: page['tables'].append(table_evidence)
    return page,png


def adjudication(batch, table, cell, choice='qwen', original=None, *, id=None, supersedes=None):
    return {**{k:cell[k] for k in ('candidate_id','evidence_sha256','cell_id','row_index','column_index','rowspan','colspan','cell_bbox','crop_sha256')},
            'id':id or 'decision-'+cell['candidate_id'],'reviewer':'fixture reviewer','choice':choice,
            'original_text':cell['qwen_reading_ref']['text'] if original is None and choice=='qwen' else original,
            'table_id':table['table_id'],'table_crop_sha256':table['table_crop_sha256'],
            'row_anchor_refs':[a['cell_id'] for a in cell['ownership']['row_anchors']],
            'column_anchor_refs':[a['cell_id'] for a in cell['ownership']['column_anchors']],
            'basis':'obscured' if choice=='unclear' else 'image_complete','reason':'frozen synthetic decision',
            'final_resolution_ref':batch,'supersedes':supersedes}


class TableCellTextTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(); self.addCleanup(directory.cleanup)
        stack = [patch.object(cell_text,'_root',return_value=Path(directory.name)),
                 patch('app.services.document_page_repair_readings._root',return_value=Path(directory.name)),
                 patch('app.services.knowledge_source_projection_service._receipt_seal_secret',return_value=b'fixture secret'),
                 patch.object(cell_text,'lock_batch')]
        for mock in stack: mock.start(); self.addCleanup(mock.stop)
        self.batch='fixture-batch'

    def proof(self, ir, targets, *, choices=None, qwen_overrides=None):
        page,png = candidate_page(ir,targets,qwen_overrides)
        base = baseline()
        snapshot = cell_text.freeze_candidates(None,base,self.batch,[page],ir,png)
        pages = deepcopy(snapshot['pages'])
        decisions=[]
        for _,table,cell in cell_text.members(pages):
            choice=(choices or {}).get(cell['cell_id'],'qwen')
            decision=adjudication(self.batch,table,cell,choice,cell['old_text'].replace('m3','m²') if choice=='custom' else None)
            cell.update(adjudication=decision,new_text=cell['old_text'].replace('m3','m²'))
            decisions.append({'candidate_id':cell['candidate_id'],'history':[decision],'final_id':decision['id']})
        entries=cell_text.manifest_entries(snapshot['pages'])
        resolution={'review_batch_id':self.batch,'candidate_manifest':entries,'decisions':sorted(decisions,key=lambda d:d['candidate_id'])}
        cell_text.import_final_resolution(None,self.batch,resolution)
        edit=local.normalize({'operation':cell_text.OPERATION,'evidence_version':cell_text.EVIDENCE_VERSION,'pages':pages,
                              'review_batch_id':self.batch,'candidate_manifest_sha256':digest(entries),
                              'final_resolution_sha256':digest(resolution),'final_resolution':resolution})
        proof={'schema_version':local.VERSION,'base':base,'crop_hash':cell_text.crop_manifest(edit['pages']),'edit':edit}
        return proof,png

    def reseal(self, proof):
        edit=proof['edit']
        edit['proof_sha256']=cell_text._proof(proof)
        edit['sealed_record']={**cell_text._proof_body(edit),'seal':'a'*64}
        edit['sealed_record_sha256']=digest(edit['sealed_record'])

    def test_column_header_and_same_literal_neighbor(self):
        self.assert_derivation('table1-1-2')

    def test_row_header_and_inherited_slots(self):
        self.assert_derivation('table1-2-1')

    def test_nonheader_row_name(self):
        self.assert_derivation('table1-4-1', bbox=False)

    def assert_derivation(self, target, bbox=True):
        ir=fixture(bbox=bbox); prior=deepcopy(ir)
        proof,png=self.proof(ir,{target}); cell_text.seal_preview(None,proof,png)
        updated,targets,consumed=local.derive(ir,proof,digest(proof))
        self.assertEqual(ir,prior); self.assertEqual(targets,{'table1'}); self.assertFalse(consumed)
        old,new=ir['tables'][0],updated['tables'][0]
        self.assertNotEqual(old['slot_map_hash'],new['slot_map_hash']); self.assertNotEqual(old['table_asset_hash'],new['table_asset_hash'])
        self.assertEqual(new['table_asset_hash'],cell_text.asset_hash(new,updated['table_cells']))
        self.assertNotEqual(old['structure_html_hash'],new['structure_html_hash']); self.assertNotEqual(ir['ir_hash'],updated['ir_hash'])
        new_by_id={c['cell_id']:c for c in updated['table_cells']}
        for old_cell in ir['table_cells']:
            cell=new_by_id[old_cell['cell_id']]
            self.assertEqual(cell['text'],old_cell['text'].replace('m3','m²') if cell['cell_id']==target else old_cell['text'])
            self.assertEqual({k:v for k,v in cell.items() if k not in ('text','text_hash','header_path_json','row_id')},
                             {k:v for k,v in old_cell.items() if k not in ('text','text_hash','header_path_json','row_id')})
        for slot in new['slot_map']:
            self.assertEqual(slot['header_path_json'],new_by_id[slot['origin_cell_id']]['header_path_json'])
            if slot['slot_kind']=='merged_inherited': self.assertEqual(slot['text'],'')
        for before,after in zip(ir['table_rows'],updated['table_rows']):
            self.assertEqual(before['cell_ids'],after['cell_ids'])
            self.assertEqual(before['row_id']!=after['row_id'],target in before['cell_ids'])
        rows=updated['table_rows']; contexts=[build_table_row_context(new,r,rows,new_by_id)['rendered_text'] for r in rows]
        self.assertTrue(any('m²' in value for value in contexts))
        self.assertIn('m²',new['structure_html'])
        readback.validate_ir(updated,deepcopy(updated))
        tables,cells=readback.expected_structure_rows(updated); readback.validate_structure_rows(updated,tables,cells)
        self.assertNotIn('text',cells[0]); cells[0]['text_hash']='forged'
        with self.assertRaisesRegex(DocumentStructureRepairError,'readback_literal_changed'):
            readback.validate_structure_rows(updated,tables,cells)
        with self.assertRaisesRegex(DocumentStructureRepairError,'ir_readback_changed'):
            readback.validate_ir(updated,ir)

    def test_stale_slot_path_even_though_hash_unchanged(self):
        ir=fixture(); table=ir['tables'][0]; cells=ir['table_cells']; cell_text.validate_matrix(table,cells)
        old_hash=table['slot_map_hash']; table['slot_map'][-1]['header_path_json']=[{'cell_id':'wrong'}]
        self.assertEqual(expand_table_slot_map(table,cells)['slot_map_hash'],old_hash)
        with self.assertRaisesRegex(DocumentStructureRepairError,'stale_slot_map'): cell_text.validate_matrix(table,cells)

    def test_two_tables_and_same_table_multi_cell_atomic(self):
        ir=fixture(two_tables=True); proof,png=self.proof(ir,{'table1-2-2','table1-2-3','table2-2-2'})
        cell_text.seal_preview(None,proof,png); updated,targets,_=local.derive(ir,proof,digest(proof))
        self.assertEqual(targets,{'table1','table2'}); self.assertEqual(sum('m²' in c['text'] for c in updated['table_cells']),3)
        stale=deepcopy(ir); stale['table_cells'][-1]['text']='different'
        with self.assertRaisesRegex(DocumentStructureRepairError,'target_table_changed'):
            local.derive(stale,proof,digest(proof))

    def test_ascii_space_anchor_equivalence_preserves_literal_evidence(self):
        ir = fixture()
        overrides = {'table1-4-2': '6  6', 'table1-1-1': 'Cate gory'}
        page, png = candidate_page(ir, {'table1-4-1'}, overrides)
        snapshot = cell_text.freeze_candidates(None, baseline(), self.batch, [page], ir, png)
        frozen_page, _, candidate = next(cell_text.members(snapshot['pages']))
        original = page['tables'][0]['cells'][0]
        self.assertEqual(frozen_page['qwen'], page['qwen'])
        self.assertEqual(candidate['ownership'], original['ownership'])
        self.assertEqual(candidate['qwen_reading_ref'], original['qwen_reading_ref'])
        self.assertEqual(candidate['crop_sha256'], original['crop_sha256'])
        self.assertEqual(candidate['old_text'], 'Quantity m3')
        changed = deepcopy(page)
        changed['tables'][0]['cells'][0]['ownership']['row_anchors'][0]['old_text'] = '6 6'
        with self.assertRaisesRegex(DocumentStructureRepairError, 'ownership_anchor_changed'):
            cell_text.freeze_candidates(None, baseline(), self.batch, [changed], ir, png)

    def test_ascii_space_anchor_rejects_new_axis_and_table_ambiguity(self):
        for label, overrides in (
            ('row', {'table1-4-2': '6 6', 'table1-2-2': '66'}),
            ('column', {'table1-1-1': 'Cate gory', 'table1-1-4': 'Category'}),
            ('new alias of exact anchor', {'table1-2-2': '6 6'}),
            ('page table', {'table1-4-2': '6 6', 'table2-4-2': '66', 'table2-1-1': 'Cate gory'}),
        ):
            with self.subTest(label=label), self.assertRaisesRegex(DocumentStructureRepairError, 'reading_table_ambiguous'):
                ir = fixture(two_tables=True)
                page, png = candidate_page(ir, {'table1-4-1'}, overrides)
                cell_text.freeze_candidates(None, baseline(), self.batch, [page], ir, png)

    def test_anchor_equivalence_rejects_non_ascii_space_and_other_characters(self):
        for reading in ('6\u30006', '\u300066', '6\t6', '6,6', '6.6'):
            with self.subTest(reading=reading), self.assertRaisesRegex(DocumentStructureRepairError, 'reading_table_ambiguous'):
                ir = fixture()
                page, png = candidate_page(ir, {'table1-4-1'}, {'table1-4-2': reading})
                cell_text.freeze_candidates(None, baseline(), self.batch, [page], ir, png)

    def test_anchor_equivalence_cannot_rebind_same_text_cell_or_wrong_table(self):
        for wrong_table in (False, True):
            with self.subTest(wrong_table=wrong_table):
                ir = fixture(two_tables=True)
                overrides = {'table1-4-2': '6 6', 'table2-4-1': 'Quantity m²'}
                page, png = candidate_page(ir, {'table1-4-1'}, overrides)
                candidate = page['tables'][0]['cells'][0]
                if wrong_table:
                    candidate['qwen_reading_ref']['table_index'] = 2
                    error = 'reading_table_ambiguous'
                else:
                    # Same old literal in R2C1, but R4C1's crop cannot bind to it.
                    candidate['cell_id'] = 'table1-2-1'
                    error = 'target_cell_changed'
                with self.assertRaisesRegex(DocumentStructureRepairError, error):
                    cell_text.freeze_candidates(None, baseline(), self.batch, [page], ir, png)

    def test_ascii_space_anchor_rule_does_not_relax_target_literal(self):
        overrides = {'table1-4-2': '6 6', 'table1-4-1': 'Quantitym²'}
        ir = fixture()
        page, png = candidate_page(ir, {'table1-4-1'}, overrides)
        page['tables'][0]['cells'][0]['qwen_reading_ref']['text'] = 'Quantity m²'
        with self.assertRaisesRegex(DocumentStructureRepairError, 'reading_reference_changed'):
            cell_text.freeze_candidates(None, baseline(), self.batch, [page], ir, png)
        proof, png = self.proof(ir, {'table1-4-1'}, qwen_overrides=overrides)
        with self.assertRaisesRegex(DocumentStructureRepairError, 'adjudication_not_approved'):
            cell_text.validate_portable(proof, png=png, sealed=False)
        edit = proof['edit']
        candidate = next(cell_text.members(edit['pages']))[2]
        candidate['adjudication']['original_text'] = candidate['new_text']
        resolution = edit['final_resolution']
        resolution['decisions'][0]['history'][0]['original_text'] = candidate['new_text']
        edit['final_resolution_sha256'] = digest(resolution)
        with self.assertRaisesRegex(DocumentStructureRepairError, 'adjudication_not_approved'):
            cell_text.validate_portable(proof, png=png, sealed=False)

    def test_exchange_adjudications_and_mutations(self):
        ir=fixture(); proof,png=self.proof(ir,{'table1-2-2','table1-2-3'}); cell_text.seal_preview(None,proof,png)
        for label, change in (
            ('swap',lambda a,b:(a.update(adjudication=deepcopy(b['adjudication'])))),
            ('masquerade',lambda a,b:a['adjudication'].update(id=b['adjudication']['id'])),
            ('crop',lambda a,b:a.update(crop_sha256=b['crop_sha256'],cell_bbox=b['cell_bbox'],crop_pixel_box=b['crop_pixel_box'])),
            ('anchor',lambda a,b:a['ownership'].update(column_anchors=[])),
            ('wrong mapping',lambda a,b:a.update(column_index=b['column_index'])),
            ('forged qwen',lambda a,b:a.update(new_text='invented')),
            ('span',lambda a,b:a.update(colspan=2)),
        ):
            with self.subTest(label=label), self.assertRaises(DocumentStructureRepairError):
                changed=deepcopy(proof); a,b=changed['edit']['pages'][0]['tables'][0]['cells']; change(a,b)
                changed['crop_hash']=cell_text.crop_manifest(changed['edit']['pages']); self.reseal(changed)
                cell_text.validate_portable(changed,png=png); cell_text.check_current(None,changed); local.derive(ir,changed,digest(changed))
        broken=deepcopy(proof); broken['edit']['pages'] *= 2
        with self.assertRaises(DocumentStructureRepairError): local.normalize(broken['edit'])
        stream=BytesIO(); Image.open(BytesIO(png)).save(stream,format='JPEG')
        with self.assertRaisesRegex(DocumentStructureRepairError,'source_image_changed'):
            cell_text.validate_portable(proof,png=stream.getvalue())

    def test_final_override_number_33_and_cannot_restore_old_decision(self):
        ir=fixture(); proof,png=self.proof(ir,{'table1-2-2'}); cell_text.seal_preview(None,proof,png)
        edit=proof['edit']; page,table,cell=next(cell_text.members(edit['pages'])); old=cell['adjudication']
        resolution=deepcopy(edit['final_resolution']); current=resolution['decisions'][0]
        final=adjudication(self.batch,table,cell,'unclear',id='main-33',supersedes=old['id'])
        current['history'].append(final); current['final_id']=final['id']
        cell_text.import_final_resolution(None,self.batch,resolution)
        with self.assertRaisesRegex(DocumentStructureRepairError,'final_index_changed'): cell_text.check_current(None,proof)
        record={**local._record_bindings(proof),'created_by':'admin','created_at':'now','source_blocks_json':'[]',
                'repair_payload_json':dumps_json(proof),'source_span_receipts_json':dumps_json(local._receipt(proof,'admin','now'))}
        document={'doc_id':'doc','source_file_id':'file','file_sha256':'a'*64}
        with (patch.object(local,'_review_document',return_value=document),
              patch.object(local,'fetch_one',return_value=record),
              patch.object(local,'_attempt',return_value={'status':'queued'}),
              patch.object(local,'_document',return_value=document),
              patch.object(local,'_baseline',return_value=(proof['base'],{'document_ir':{**ir,'page_coverage':{'pages':[{},{}]}}},{},{})),
              patch.object(local,'_render',return_value=(png,proof['crop_hash'])),
              patch.object(local,'_check_cell_table_visibility'),
              patch.object(local,'execute') as insert):
            with self.assertRaisesRegex(DocumentStructureRepairError,'final_index_changed'):
                local.confirm(MagicMock(),'file',legacy.decision(proof),'admin')
            with self.assertRaisesRegex(DocumentStructureRepairError,'final_index_changed'):
                local.prepare(MagicMock(),'doc',record,proof)
            insert.assert_not_called()
        with (patch.object(local,'_review_document',return_value=document),
              patch.object(local,'fetch_one',return_value=record),
              patch.object(local,'_attempt',return_value={'status':'already_active'}),
              patch.object(local,'_baseline') as get_base,patch.object(local,'execute') as insert):
            self.assertEqual(local.confirm(MagicMock(),'file',legacy.decision(proof),'admin')['status'],'already_active')
            get_base.assert_not_called(); insert.assert_not_called()
        with self.assertRaisesRegex(DocumentStructureRepairError,'adjudication_history_changed'):
            cell_text.import_final_resolution(None,self.batch,edit['final_resolution'])
        forgery=deepcopy(proof); forgery['edit']['final_resolution']=resolution; forgery['edit']['final_resolution_sha256']=digest(resolution)
        self.reseal(forgery)
        with self.assertRaisesRegex(DocumentStructureRepairError,'final_adjudication_changed'): cell_text.validate_portable(forgery)
        forgery['edit']['pages'][0]['tables'][0]['cells'][0]['adjudication']=final; self.reseal(forgery)
        with self.assertRaisesRegex(DocumentStructureRepairError,'adjudication_not_approved'): cell_text.validate_portable(forgery)

    def test_rollback_scope_independent_of_declarations(self):
        from app.services.document_page_text_repair_service import confirmation_hash

        base=baseline()
        first={'repair_id':'cell','repair_kind':'table','source_document_id':'doc','source_file_id':'file',
               'source_file_sha256':'a'*64,'base_parse_run_id':'parse','base_document_ir_hash':base['base_document_ir_hash'],
               'repair_payload_json':dumps_json({'schema_version':local.VERSION,'base':base,'edit':{'operation':cell_text.OPERATION}})}
        p1_hash=digest('p1-ir'); p1_projection_hash=digest('p1-projection')
        body={'identity':{'doc_id':'doc','file_id':'file','source_sha256':'a'*64,'parse_run_id':'p1',
                          'projection_id':'projection1','ir_hash':p1_hash},'base_projection_hash':p1_projection_hash}
        body['confirmation_hash']=confirmation_hash(body)
        second={**first,'repair_id':'text','repair_kind':'page_text','base_parse_run_id':'p1',
                'base_document_ir_hash':p1_hash,'repair_hash':body['confirmation_hash'],'repair_payload_json':dumps_json(body)}
        common={'source_document_id':'doc','source_file_id':'file','source_file_sha256':'a'*64,'parse_status':'success'}
        runs={'parse':{**common,'document_ir_hash':base['base_document_ir_hash']},
              'p1':{**common,'document_ir_hash':p1_hash,'structure_repair_id':'cell'},
              'p2':{**common,'structure_repair_id':'text'}}
        def projection(run, hash, ir_hash):
            return {'source_document_id':'doc','parse_run_id':run,'projection_hash':hash,'document_ir_hash':ir_hash,
                    'activated_at':'now','status':'superseded'}
        projections={'projection':projection('parse',base['base_projection_hash'],base['base_document_ir_hash']),
                     'projection1':projection('p1',p1_projection_hash,p1_hash)}
        def scope(run, projection): return {'doc_id':'doc','parse_run_id':run,'projection_id':projection}
        active=[scope('p2','projection2')]; retained=[scope('parse','projection'),scope('p1','projection1')]
        repairs={'cell':first,'text':second}
        required={('doc','parse','projection'),('doc','p1','projection1')}
        self.assertEqual(kb_package.required_cell_repair_scopes(active,runs,repairs,projections),required)
        for incomplete in ([],retained[:1],retained[1:]):
            with self.assertRaisesRegex(kb_package.Stop,'rollback_scope_missing'):
                kb_package.validate_cell_rollback_members(None,{'scopes':active,'retained_scopes':incomplete},runs,repairs,projections,{})

        # All member rows are frozen independently from the signed projection artifacts.
        manifest={'scopes':active,'retained_scopes':retained}
        tables={name:[] for name in ('kb_chunks','retrieval_chunks','document_tables','document_table_cells')}
        objects={}; points=[]
        from app.services.document_ir_repository_service import DOCUMENT_IR_FILE
        for item in active+retained:
            parse,project_id=item['parse_run_id'],item['projection_id']
            row=projections.setdefault(project_id,projection(parse,digest(project_id),digest(parse)))
            state='active' if item in active else 'superseded'
            row.update(artifact_path=project_id,write_token='token',status=state)
            runs[parse]['artifact_paths_json']=parse
            runs[parse]['document_ir_hash']=row['document_ir_hash']
            objects[parse]={**fixture(),'parse_run_id':parse,'ir_hash':row['document_ir_hash']}
            chunk={'chunk_id':'chunk-'+parse,'evidence_text':'m²','search_text':'m² search',
                   'evidence_text_hash':digest('m²'),'search_text_hash':digest('m² search'),'source_ref':{'cell_ids':['table1-2-2']}}
            objects[project_id]={'source_document_id':'doc','parse_run_id':parse,'projection_id':project_id,
                                 'projection_hash':row['projection_hash'],'document_ir_hash':row['document_ir_hash'],'chunks':[chunk]}
            table_rows,cell_rows=readback.expected_structure_rows(objects[parse])
            local_rows,pg_rows=readback.expected_chunk_rows(objects[project_id],'token')
            local_rows[0]['projection_status']='verified'
            pg_rows[0].update(is_searchable=state=='active',lifecycle_status=state,retrieval_tier='canonical')
            for name,rows in zip(tables,(local_rows,pg_rows,table_rows,cell_rows)):
                tables[name].extend(rows)
            points.append({'id':int(hashlib.sha1(chunk['chunk_id'].encode()).hexdigest()[:15],16),'vector':[1.0],
                           'payload':{'doc_id':'doc','run_id':parse,'projection_id':project_id,'source_scope':'kb',
                                      'chunk_id':chunk['chunk_id'],'projection_write_token':'token',
                                      'text_hash':chunk['evidence_text_hash'],'evidence_text_hash':chunk['evidence_text_hash'],
                                      'search_text_hash':chunk['search_text_hash'],'source_ref':chunk['source_ref']}})
        declared={key:key for key in objects}
        with (patch.object(kb_package,'load_table_rows',side_effect=lambda _,name,__:tables[name]),
              patch.object(kb_package,'load_package_points',side_effect=lambda _:points),
              patch.object(kb_package,'load_ir_artifact_paths',side_effect=lambda value:{'files':{DOCUMENT_IR_FILE:value}}),
              patch.object(kb_package,'load_projection_blob',side_effect=objects.__getitem__),
              patch.object(kb_package,'load_document_ir_blob',side_effect=objects.__getitem__)):
            kb_package.validate_cell_rollback_members(None,manifest,runs,repairs,projections,declared)
            for row, field, bad, code in (
                    (tables['kb_chunks'][1], 'projection_status', 'staged', 'readback_search_state_changed'),
                    (tables['retrieval_chunks'][1], 'is_searchable', True, 'readback_search_state_changed'),
                    (tables['retrieval_chunks'][1], 'lifecycle_status', 'staged', 'readback_search_state_changed'),
                    (tables['retrieval_chunks'][0], 'retrieval_tier', 'semantic_search_unit', 'readback_search_state_changed'),
                    (projections['projection'], 'status', 'active', 'rollback_projection_state_invalid'),
                    (projections['projection'], 'activated_at', None, 'ancestry_invalid'),
                    (projections['projection2'], 'status', 'verified', 'rollback_projection_state_invalid')):
                with self.subTest(field=field,bad=bad), patch.dict(row,{field:bad}):
                    with self.assertRaisesRegex(kb_package.Stop,code):
                        kb_package.validate_cell_rollback_members(None,manifest,runs,repairs,projections,declared)
            with self.assertRaisesRegex(kb_package.Stop,'rollback_artifact_missing'):
                kb_package.validate_cell_rollback_members(None,manifest,runs,repairs,projections,
                                                         {k:v for k,v in declared.items() if k!='parse'})
            tables['retrieval_chunks']=[r for r in tables['retrieval_chunks'] if r['run_id']!='parse']
            points[:]=[p for p in points if p['payload']['run_id']!='parse']
            with self.assertRaisesRegex(kb_package.Stop,'readback_members_changed'):
                kb_package.validate_cell_rollback_members(None,manifest,runs,repairs,projections,declared)

    def test_incomplete_or_revoked_index_and_wrong_ocr_reference(self):
        ir=fixture(); proof,png=self.proof(ir,{'table1-2-2'})
        for change in (lambda r:r['decisions'].clear(), lambda r:r['decisions'].append(deepcopy(r['decisions'][0]))):
            altered=deepcopy(proof); res=altered['edit']['final_resolution']; change(res)
            altered['edit']['final_resolution_sha256']=digest(res)
            with self.assertRaisesRegex(DocumentStructureRepairError,'final_index_changed'):
                cell_text.validate_portable(altered,png=png,sealed=False)
        changed=deepcopy(proof); page,table,cell=next(cell_text.members(changed['edit']['pages']))
        cell['rapidocr_reading_ref'].update(location='located',line_indices=[1],lines=page['rapidocr']['lines'])
        cell['evidence_sha256']=cell_text.evidence_digest(changed['base'],self.batch,page,table,cell)
        with self.assertRaisesRegex(DocumentStructureRepairError,'reading_reference_changed'):
            cell_text.validate_portable(changed,png=png,sealed=False)
        final=deepcopy(proof['edit']['final_resolution']); decision=final['decisions'][0]
        revoked={**decision['history'][0],'id':'revoked','choice':'revoked','supersedes':decision['final_id']}
        decision['history'].append(revoked); decision['final_id']='revoked'
        cell_text.import_final_resolution(None,self.batch,final)
        with self.assertRaisesRegex(DocumentStructureRepairError,'final_index_changed'):
            cell_text.seal_preview(None,proof,png)

    def test_existing_note_marker_and_binding(self):
        target='table1-2-2'
        for separator,accepted in ((' ',True),('',False)):
            with self.subTest(accepted=accepted):
                self.batch='fixture-note-'+str(accepted)
                ir=fixture(); table=ir['tables'][0]
                table['footnote']=['¹Inventory note']
                table['reviewed_table_notes']={'1':{'marker':'1','scope':'cells','cell_ids':[target],'source':'original'}}
                cell=next(c for c in ir['table_cells'] if c['cell_id']==target)
                cell['text']+=''+separator+'¹'; cell['text_hash']=sha256_uri(cell['text'])
                table['header_rows_json']=assign_table_header_paths(ir['table_cells'])
                apply_table_matrix_contract(table,ir['table_cells']); ir=rebuild_document_ir_derived_fields(ir)
                proof,png=self.proof(ir,{target}); cell_text.seal_preview(None,proof,png)
                if accepted:
                    updated,_,_=local.derive(ir,proof,digest(proof))
                    self.assertEqual(updated['tables'][0]['reviewed_table_notes'],table['reviewed_table_notes'])
                else:
                    with self.assertRaisesRegex(DocumentStructureRepairError,'note_binding_changed'):
                        local.derive(ir,proof,digest(proof))

    def test_custom_exact_whitespace_and_portable_old_new_records(self):
        ir=fixture(); proof,png=self.proof(ir,{'table1-2-2'},choices={'table1-2-2':'custom'},
                                        qwen_overrides={'table1-2-2':'Quantity  m²'})
        cell_text.seal_preview(None,proof,png)
        records=[]
        _, note = legacy.LocalTableGeometryTests().note_case()
        for candidate in (payload(edit_grid()),payload(note),proof):
            row={**local._record_bindings(candidate),'created_by':'admin','created_at':'now','source_blocks_json':'[]',
                 'repair_payload_json':dumps_json(candidate),'source_span_receipts_json':dumps_json(local._receipt(candidate,'admin','now'))}
            kb_package.validate_repair_payloads(row); records.append(row)
        self.assertEqual(proof['edit']['pages'][0]['tables'][0]['cells'][0]['new_text'],'Quantity m²')
        self.assertEqual(proof['edit']['pages'][0]['tables'][0]['cells'][0]['qwen_reading_ref']['text'],'Quantity  m²')
        self.assertEqual(len(records),3)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp); (path/'tables').mkdir(); member_file=path/'tables/document_structure_repairs.jsonl'
            member_file.write_text(''.join(json.dumps(record)+'\n' for record in records))
            manifest={'format':kb_package.MEMBER_FORMAT,'tables':{'document_structure_repairs':{'columns':[],'pk':['repair_id']}}}
            self.assertEqual(list(kb_package.load_table_rows(path,'document_structure_repairs',manifest)),records)
            manifest['format']=kb_package.FORMAT
            with self.assertRaisesRegex(kb_package.Stop,'member_format_required'):
                list(kb_package.load_table_rows(path,'document_structure_repairs',manifest))
            member_file.write_text(''.join(json.dumps(record)+'\n' for record in records[:2]))
            self.assertEqual(list(kb_package.load_table_rows(path,'document_structure_repairs',manifest)),records[:2])

    def test_pg_search_text_tampering_and_pair_membership(self):
        projection={'source_document_id':'doc','parse_run_id':'parse','projection_id':'projection','chunks':[
            {'chunk_id':'chunk','evidence_text':'m²','search_text':'m² search','evidence_text_hash':digest('e'),
             'search_text_hash':digest('s'),'source_ref':{'cell_ids':['c']}}]}
        local_rows,pg=readback.expected_chunk_rows(projection,'token'); readback.validate_chunk_rows(projection,'token',local_rows,pg)
        for name,rows in (('kb',local_rows),('pg',pg)):
            with self.subTest(name=name):
                changed=deepcopy(rows); changed[0]['search_text']='m3 search'
                with self.assertRaisesRegex(DocumentStructureRepairError,'readback_literal_changed'):
                    readback.validate_chunk_rows(projection,'token',changed if name=='kb' else local_rows,changed if name=='pg' else pg)
        with self.assertRaisesRegex(DocumentStructureRepairError,'readback_members_changed'):
            readback.validate_chunk_rows(projection,'token',[],[])
        with self.assertRaisesRegex(DocumentStructureRepairError,'vector_readback_unavailable'):
            readback.validate_point_members(projection,None)
        with self.assertRaisesRegex(DocumentStructureRepairError,'vector_readback_changed'):
            readback.validate_point_members(projection,[])
        point={'id':int(hashlib.sha1(b'chunk').hexdigest()[:15],16),'vector':[1.0],'payload':{
            'chunk_id':'chunk','doc_id':'doc','run_id':'parse','projection_id':'projection','source_scope':'kb',
            'text_hash':digest('e'),'evidence_text_hash':digest('e'),'search_text_hash':digest('s'),
            'source_ref':{'cell_ids':['c']},'projection_write_token':'token'}}
        readback.validate_point_members(projection,[point],write_token='token')
        point['payload']['search_text_hash']=digest('bad')
        with self.assertRaisesRegex(DocumentStructureRepairError,'vector_readback_changed'):
            readback.validate_point_members(projection,[point],write_token='token')
