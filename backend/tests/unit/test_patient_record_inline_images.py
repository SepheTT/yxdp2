"""Position-only image metadata; offline, no OCR or model calls."""
import copy
from dataclasses import asdict
from pathlib import Path
import unittest
from unittest.mock import patch
import fitz
from app.services import patient_record_inline_images as images
from app.services import patient_record_pages as pages
from app.services.patient_record_processing import content_units
from app.services.patient_record_reading import page_reading_view
from app.services.patient_record_sourceqa_chunks import fragments
from app.services.patient_record_qa_evidence import register, valid_subset

S4 = Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2/docs/病历导出/山东省_济南市儿童医院_1238805_20260301.pdf')

class Classification(unittest.TestCase):
    def test_signature(self):
        for label in ('签名：','主管医师：','护士签名','负责人：','记录者：','评估者：'):
            self.assertEqual(images.classify(label,'2026年',left_gap=5,right_gap=5),'signature')
    def test_inline(self):
        self.assertEqual(images.classify('我对以上情况表示理解，我','接受术后疼痛治疗',left_gap=7,right_gap=0),'handwriting_inline')
    def test_ambiguous_other(self):
        for left,right,gap in [('','接受',0),('正文','',0),('正文','下栏正文',100),('医师已说明风险','接受',3),('我同意医师','进行处理',3)]:
            self.assertEqual(images.classify(left,right,left_gap=gap,right_gap=gap),'other')
    def test_annotation_is_not_literal_evidence(self):
        text='我 接受术后疼痛治疗'
        markers=[dict(char_offset=1,kind='handwriting_inline',bbox=[1,2,3,4])]
        rendered=images.render_text(text,markers)
        self.assertIn('我'+images.MARKERS['handwriting_inline']+'接受',rendered)
        context=dict(qa_run_id='q',encounter_id='e',version_id='v',parse_run_id='p',document_id='d',user_id='u')
        with patch('app.services.patient_record_qa_evidence.execute'):
            receipt=register(None,context,'q',unit_id='c',page_no=27,representation='sourceqa_fragment',start=0,end=len(text),text=text,quality='original',citation_eligible=True)
        receipt['returned']=True
        self.assertTrue(valid_subset(receipt,{'excerpt':text},qa_run_id='q',user_id='u'))
        self.assertFalse(valid_subset(receipt,{'excerpt':rendered},qa_run_id='q',user_id='u'))

@unittest.skipUnless(S4.exists(), 's4 原始 PDF 不在指定本地路径；不替换为合成病历')
class RealPage(unittest.TestCase):
    def setUp(self):
        with fitz.open(S4) as pdf:
            self.page=pages.inspect_page(pdf[26],27,'offline')
        self.transcript=asdict(self.page)
        self.units=content_units(self.page)
    def test_real_qa_reading(self):
        view=page_reading_view(self.transcript,self.units,view='all',include_inline_images=True)
        chunks=fragments({'page':self.transcript,**view},{},27)
        reading='\n'.join(c['text'] for c in chunks)
        self.assertIn('我'+images.MARKERS['handwriting_inline']+'接受术后疼痛治疗',reading)
        self.assertNotIn(images.MARKERS['handwriting_inline'],'\n'.join(c['evidence_text'] for c in chunks))
        self.assertIn('我',self.page.selected_text)
        self.assertNotIn(images.MARKERS['handwriting_inline'],self.page.selected_text)
    def test_m4_input_and_work_are_identical(self):
        from app.services import patient_record_facts as facts
        before=copy.deepcopy(self.units)
        for u in before: u['content'].pop('inline_images',None)
        old_transcript=copy.deepcopy(self.transcript)
        old_transcript['quality_signals']=[s for s in old_transcript['quality_signals'] if s['code']!='inline_handwriting']
        old=page_reading_view(old_transcript,before)['units']
        new=page_reading_view(self.transcript,self.units)['units']
        self.assertEqual(new,old)
        snapshot=lambda units: dict(units=units,documents=[],roles={},failed_pages=[])
        self.assertEqual(facts.encode(snapshot(new)),facts.encode(snapshot(old)))
        self.assertEqual(facts.build_work(snapshot(new)),facts.build_work(snapshot(old)))
    def test_scan_page_has_no_markers(self):
        with fitz.open(S4) as pdf:
            page=pdf[26]
            self.assertEqual(images.detect(page,asdict(self.page)['blocks'],scan=True),{})

class BackfillAndProjection(unittest.TestCase):
    @unittest.skipUnless(S4.exists(), 's4 原始 PDF 缺失，不能运行真实补算')
    def test_backfill_idempotent_and_m4_byte_identical(self):
        from scripts.patient_record_inline_images_backfill import plan_page
        with fitz.open(S4) as pdf:
            p=pages.inspect_page(pdf[26],27,'offline')
            transcript=asdict(p);units=content_units(p)
            for u in units:u['content'].pop('inline_images',None)
            transcript.pop('inline_images',None)
            transcript['quality_signals']=[s for s in transcript['quality_signals'] if s['code']!='inline_handwriting']
            before=copy.deepcopy((transcript,units))
            planned,signals=plan_page(pdf[26],transcript,units,transcript['quality_signals'])
            again,next_signals=plan_page(pdf[26],transcript,planned,signals)
        self.assertEqual((transcript,units),before)
        self.assertEqual((planned,signals),(again,next_signals))
        self.assertEqual(page_reading_view(transcript,units),page_reading_view(transcript,planned))
        self.assertTrue(any(s['code']=='inline_handwriting' for s in signals))

    def test_table_marker_survives_physical_and_reading_views(self):
        marker=dict(char_offset=3,bbox=[52,21,65,29],kind='signature')
        block=dict(unit_id='1:blocks:0',page_no=1,order_index=0,unit_type='paragraph',full_text='护士：',
            source=dict(method='text_layer',collection='blocks',index=0,page_no=1),
            content=dict(text='护士：',bbox=[0,21,30,29],inline_images=[marker]),table_ref=None,
            coordinates={},quality={},usage_restrictions=[])
        table=dict(unit_id='1:tables:0',page_no=1,order_index=1,unit_type='table',full_text='raw',
            source=dict(method='text_layer',collection='tables',index=0,page_no=1),
            content=dict(bbox=[0,0,100,40]),table_ref={'raw_structure':{'rows':[['项目','签名'],['护士：','']],
                'cells':[[0,0,50,20],[50,0,100,20],[0,20,50,40],[50,20,100,40]]}},
            coordinates={},quality={},usage_restrictions=[])
        markers=images.table_annotations(table,[block,table])
        self.assertEqual(len(markers),1)
        projected=images.render_text('项目 签名\n护士： ',markers)
        self.assertIn('［签名］',projected)
        content={'units':[block,table],'selected_source':'text_layer','page':{}}
        chunk=fragments(content,{},1)[0]
        self.assertEqual(chunk['text'].count('［签名］'),2)
        self.assertNotIn('［签名］',chunk['evidence_text'])

    def test_model_sees_non_citable_annotation_and_receipt_uses_original(self):
        from app.services.source_qa_service import model_sources
        from app.services.patient_record_sourceqa_service import public_result
        from backend.tests.unit.test_patient_record_sourceqa_trial import unit, answer
        raw='我 接受术后疼痛治疗'
        marker=dict(char_offset=1,kind='handwriting_inline',bbox=[1,2,3,4])
        u=unit(text=images.render_text(raw,[marker]),evidence_text=raw,system_annotations=[marker],physical_spans=[{}])
        visible=model_sources({'S1':u},'source-qa/v2')[0]
        self.assertIn(images.MARKERS['handwriting_inline'],visible['text'])
        self.assertFalse(visible['system_annotations']['citable'])
        with patch('app.services.patient_record_qa_evidence.register',return_value={}) as mocked, patch('app.services.patient_record_qa_evidence.mark_returned'):
            public_result(None,dict(qa_run_id='q',version_id='v'),answer('待核对[S1]'),{'S1':u})
        self.assertEqual(mocked.call_args.kwargs['text'],raw)
        self.assertEqual(mocked.call_args.kwargs['end'],len(raw))

    @unittest.skipUnless(S4.exists(), 's4 原始 PDF 缺失')
    def test_real_page_read_adapter_and_changed_annotation_identity(self):
        from app.services import patient_record_sourceqa_index as index
        from app.services import patient_record_sourceqa_reading as reading
        from app.services.document_source_reading_service import ReadingBudget
        with fitz.open(S4) as pdf:p=pages.inspect_page(pdf[26],27,'offline')
        t=asdict(p)
        view={'page':t,**page_reading_view(t,content_units(p),view='all',include_inline_images=True)}
        c=dict(version_id='v',version_revision=1,document_id='d',parse_run_id='p',page_manifest='m',file_sha256='sha',directory={})
        v=dict(file_id='f',uploaded_by='u');r=dict(parse_run_id='p')
        with patch.object(index.access,'page_content',return_value=view),patch.object(reading,'live',return_value=(c,v,r)):
            hits=index.page_units(None,c,v,r,27)
            units,_=reading.read(None,{},[],ReadingBudget(max_total_bytes=100000),lambda:None,pages=[27])
            self.assertIn('我'+images.MARKERS['handwriting_inline']+'接受术后疼痛治疗','\n'.join(u['text'] for u in units))
            self.assertTrue(all(u['page_handwriting_signal'] for u in units))
            target=next(h for h in hits if any(m['kind']=='handwriting_inline' for m in h['system_annotations']))
            self.assertEqual(index.hydrate(None,c,v,r,[target])[0]['evidence_text'],target['evidence_text'])
            changed=copy.deepcopy(view)
            for u in changed['units']:
                for m in u['content'].get('inline_images',[]):m['kind']='other'
            with patch.object(index.access,'page_content',return_value=changed):
                with self.assertRaisesRegex(ValueError,'CONTENT_MISMATCH'):
                    index.hydrate(None,c,v,r,[target])
