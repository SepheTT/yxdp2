"""fix2 tests written before implementation; physical fixtures, no services."""
import csv
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from app.services import patient_record_sourceqa_index as idx, patient_record_sourceqa_reading as reading
from app.services import source_qa_service as qa, patient_record_sourceqa_service as trial
from app.services.source_qa_contract import ANSWER_FIDELITY_POLICY
from app.services.document_source_reading_service import ReadingBudget

ROOT=Path(__file__).resolve().parents[3]
from tests.support.patient_record_real_fixture import resolve_real_fixture
C=dict(version_id='v',version_revision=1,document_id='d',parse_run_id='p',page_manifest='m',file_sha256='sha')
V=dict(upload_sequence=1,file_id='f',uploaded_by='u')

def raw(uid,text,kind='paragraph',order=0):
    return dict(unit_id=uid,full_text=text,unit_type=kind,order_index=order,source={'method':'text_layer'},table_ref={'raw_structure':{'rows':[[line] for line in text.splitlines()]}} if kind=='table' else {},usage_restrictions=[])
def node(name,ids,start=28,end=28):
    return dict(document_id=name,document_type=name,unit_ids=ids,start_page=start,end_page=end)
def chunks(units,directory,page=28):
    with patch.object(idx.access,'page_content',return_value={'units':units,'selected_source':'text_layer','page':{}}):
        return idx.page_units(None,{**C,'directory':directory},V,{'parse_run_id':'p'},page)

class Fix2(unittest.TestCase):
    def test_title_merged_and_physical_ranges(self):
        units=[raw('h','长期医嘱单'),raw('t','时间 药物\n08:00 维生素B6', 'table',1)]
        rows=chunks(units,{'items':[node('长期医嘱单',['h','t'])]})
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['doc_title'],'长期医嘱单（第 28 页）')
        self.assertEqual([s['unit_id'] for s in rows[0]['physical_spans']],['h','t'])
        self.assertIn('维生素B6',rows[0]['text'])

    def test_real_s1_28_29(self):
        root=resolve_real_fixture('patient_record_facts/eval_pages/s1', required='content_units.csv')
        directory=json.loads((root/'structure_result.json').read_text())
        with (root/'content_units.csv').open() as stream:records=list(csv.DictReader(stream))
        for page,title in [(28,'长期医嘱单'),(29,'临时医嘱单')]:
            us=[]
            for r in records:
                if int(r['page_no'])!=page:continue
                u={k:(int(v) if k in ('page_no','order_index') else v) for k,v in r.items() if not k.endswith('_json')}
                u.update({k[:-5]:json.loads(v) if v else None for k,v in r.items() if k.endswith('_json')});us.append(u)
            transcript=json.loads((root/f'p{page:03d}_transcript.json').read_text())
            with patch.object(idx.access,'page_content',return_value={'units':us,'selected_source':transcript['selected_source'],'page':{}}):
                rows=idx.page_units(None,{**C,'directory':directory},V,{'parse_run_id':'p'},page)
            self.assertTrue(rows)
            self.assertTrue(all(r['doc_title'].startswith(title) for r in rows),[r['doc_title'] for r in rows])
            self.assertTrue(all(len(r['text'])>30 for r in rows))

    def test_long_table_header_is_context_not_injected_evidence(self):
        text='时间 药物\n'+''.join(f'{i:04d} '+ '药物内容'*25+'\n' for i in range(40))
        rows=chunks([raw('t',text,'table')],{'items':[node('临时医嘱单',['t'])]})
        self.assertGreater(len(rows),2)
        for r in rows:
            self.assertIn('时间 药物',r['search_text'])
            self.assertLessEqual(len(r['text']),1500)
            for span in r['physical_spans']:
                self.assertEqual(text[span['start']:span['end']],r['text'][span['chunk_start']:span['chunk_end']])
        self.assertNotIn('时间 药物',rows[1]['text'])

    def test_fallback_and_old_projection(self):
        rows=chunks([raw('a','姓名'),raw('b','正文'*100,order=1)],{'items':[]})
        self.assertEqual(len(rows),1);self.assertEqual(rows[0]['doc_title'],'未识别文书（第 28 页）')
        self.assertTrue(rows[0]['structure_fallback'])
        self.assertTrue(idx.projection(C).startswith('pr-sourceqa-v4:'))
        with patch.object(idx,'fetch_one',return_value={'projection_id':idx.projection(C).replace('v4:','v3:'),'collection_name':'c','chunk_count':1}),patch('app.core.config.get_settings',return_value=SimpleNamespace(qdrant_collection='c')):
            with self.assertRaisesRegex(ValueError,'STALE'):idx.require_index(None,C)
        with self.assertRaisesRegex(ValueError,'SCOPE_MISMATCH'):
            idx.hydrate(None,C,V,{},[{**rows[0],'projection_id':'pr-sourceqa-v1:old'}])

    def test_read_stays_in_document_and_records_budget_gap(self):
        directory={'items':[node('长期医嘱单',['a','b'],28,29),node('临时医嘱单',['x'],28,28)]}
        a,b,x=[dict(chunk_id=k,source_unit_id=k,record_document_id=d,page_no=p,text='正文'*100) for k,d,p in [('a','长期医嘱单',28),('b','长期医嘱单',29),('x','临时医嘱单',28)]]
        with patch.object(reading,'live',return_value=({**C,'directory':directory},V,{})),patch.object(idx,'hydrate',return_value=[a]),patch.object(idx,'page_units',side_effect=lambda c,ctx,v,r,p:[a,x] if p==28 else [b]):
            rows,trace=reading.read(None,{},[a],ReadingBudget(),lambda:None)
            self.assertEqual([r['chunk_id'] for r in rows],['a','b'])
            rows,trace=reading.read(None,{},[a],ReadingBudget(max_total_bytes=len(a['text'].encode())),lambda:None)
            self.assertEqual(trace['omitted_chunk_ids'],['b']);self.assertFalse(trace['complete'])

    def test_chinese_name_limit_is_explicit_not_new_gate(self):
        source={'S1':{'doc_title':'临时医嘱单（第 29 页）','text':'时间 药物 执行时间'}}
        answer={'kind':'answer','body':'长期医嘱单[S1]','completeness':'answered'}
        for correction in (True,False):
            got,feedback=qa.name_citation_outcome(answer,{'question':'列出长期医嘱','answer_fidelity_policy':ANSWER_FIDELITY_POLICY},source,can_correct=correction)
            self.assertEqual(got,answer);self.assertIsNone(feedback)
        self.assertEqual(qa.model_sources({'S1':{**chunks([raw('a','数据')],{'items':[node('临时医嘱单',['a'])]})[0]}},'source-qa/v2')[0]['document_title'],'临时医嘱单（第 28 页）')


    def test_directory_binding_and_failed_page_fallback(self):
        directory={'items':[node('长期医嘱单',['a'])]}
        self.assertNotEqual(idx.projection(C),idx.projection({**C,'directory':directory}))
        with patch.object(idx,'load_directory',return_value={'items':[]}),patch.object(idx,'fetch_one') as sql:
            with self.assertRaisesRegex(ValueError,'STRUCTURE_CHANGED'):
                idx.require_index(None,{**C,'directory':directory})
            sql.assert_not_called()
        rows=chunks([raw('a','原文正文')],{**directory,'failed_pages':[28]})
        self.assertTrue(rows[0]['structure_fallback'])
        self.assertEqual(rows[0]['doc_title'],'未识别文书（第 28 页）')

    def test_same_page_two_documents_and_unknown_body(self):
        rows=chunks([raw('a','长期医嘱内容'*50),raw('b','临时医嘱内容'*50,order=1),raw('c','未知正文',order=2)],
                    {'items':[node('长期医嘱单',['a']),node('临时医嘱单',['b'])]})
        self.assertEqual([r['record_document_id'] for r in rows],['长期医嘱单','临时医嘱单','unrecognized-page:28'])
        self.assertNotIn('临时',rows[0]['text'])

    def test_multiline_header_and_cells_keep_rows_intact(self):
        rows=[['起始','停止'],['日期','医嘱内容','执行时间']]+[[f'{i:04d}', '甲'*80+'\n'+'乙'*80] for i in range(20)]
        text='\n'.join(' '.join(row) for row in rows)
        u=raw('t',text,'table');u['table_ref']={'raw_structure':{'rows':rows}}
        parts=chunks([u],{'items':[node('临时医嘱单',['t'])]})
        for p in parts:
            self.assertIn('日期 医嘱内容 执行时间',p['search_text'])
            view=qa.model_sources({'S1':p},'source-qa/v2')[0]
            self.assertFalse(view['table_header_context']['citable'])
            self.assertEqual(view['text'],p['text'])
            for i in range(20):
                if f'{i:04d}' in p['text']:self.assertIn(' '.join(rows[i+2]),p['text'])

    def test_merged_receipt_keeps_spans_scan_and_page_url(self):
        u=raw('a','血氧98%');u['source']['method']='ocr'
        with patch.object(idx.access,'page_content',return_value={'units':[u],'selected_source':'ocr','page':{}}):
            part=idx.page_units(None,{**C,'directory':{'items':[]}},V,{'parse_run_id':'p'},28)[0]
        context={**C,'qa_run_id':'q','encounter_id':'e','user_id':'u'}
        with patch('app.services.patient_record_qa_evidence.execute'):
            result=trial.public_result(None,context,{'kind':'answer','body':'血氧98%[S1]','completeness':'answered'},{'S1':part})
        receipt=result['citations'][0]
        self.assertEqual(receipt['physical_spans'],part['physical_spans'])
        self.assertEqual(receipt['excerpt'],part['text'])
        self.assertTrue(receipt['scan_origin']);self.assertIn('/pages/28.png',receipt['original_page_url'])
        self.assertIn('扫描',receipt['notice'])

    def test_huge_row_is_not_sliced_and_gap_reported(self):
        text='表头\n'+'一'*9000
        parts=chunks([raw('h','标题'),raw('t',text,'table',1)],{'items':[node('临时医嘱单',['h','t'])]})
        self.assertTrue(any(p['oversized_row'] for p in parts))
        with patch.object(reading,'live',return_value=({**C,'directory':{'items':[]}},V,{})),patch.object(idx,'hydrate',return_value=parts),patch.object(idx,'page_units',return_value=parts):
            rows,trace=reading.read(None,{},parts,ReadingBudget(),lambda:None)
        self.assertFalse(trace['complete']);self.assertTrue(trace['omitted_chunk_ids'])
