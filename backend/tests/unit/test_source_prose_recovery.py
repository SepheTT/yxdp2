import copy
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
import pymupdf as fitz
from app.services import document_mineru_ir_service as ir
from app.services import document_table_page_safety_service as safety


class SentenceRecoveryTests(unittest.TestCase):
    def recover(self, native, parser):
        geometry = {'words':[{'text':native,'bbox':[100,100,900,300],
                            'block_no':0,'line_no':0,'word_no':0}],
                    'source_page_text_hash':'page','verifier_engine':'test'}
        return ir._verified_sentence_salvage_fragments(parser_text=parser,page_no=1,
            bbox=[90,90,910,310],source_file_sha256='source',page_geometry=geometry)

    def test_exact_complete_sentence_keeps_unresolved_remainder(self):
        sentence='This source statement contains its necessary condition and limitation。'
        result=self.recover(sentence+'Broken appendix1。',sentence+'Broken appendix2。')
        self.assertEqual(len(result),2)
        self.assertEqual(result[0]['text'],sentence)
        self.assertEqual(result[0]['source_fragment_coverage_status'],'partial')
        self.assertEqual(result[-1]['source_boundary_receipt']['status'],'unresolved')
        self.assertIn('appendix2', result[-1]['text'])

    def test_changed_number_operator_or_qualification_is_not_salvaged(self):
        sentence='Only when measured pressure is > 50 units should this procedure apply。'
        for other in (sentence.replace('50','60'),sentence.replace('>','<'),
                      sentence.replace('Only when','Except when')):
            self.assertEqual(self.recover(sentence+'Tail A。',other+'Tail B。'),[])

    def test_duplicate_sentence_is_not_guessed(self):
        sentence='This source statement contains its necessary condition and limitation。'
        self.assertEqual(self.recover(sentence+'Tail A。',sentence+sentence+'Tail B。'),[])


class PageRecoveryTests(unittest.TestCase):
    def test_real_pdf_alignment_and_filters_bind_exact_prose(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'source.pdf'
            with fitz.open() as pdf:
                page=pdf.new_page(width=1000,height=1000)
                page.insert_text((100,150),'Verified independent source paragraph outside table.')
                page.insert_text((100,500),'BROKEN TABLE')
                pdf.save(path)
            paragraph={'item_id':'prose','type':'paragraph','page_idx':0,'order_index':0,
                       'bbox':[90,120,800,160],
                       'content':{'text':'Verified independent source paragraph outside table.'}}
            table={'item_id':'table','type':'table','page_idx':0,'bbox':[90,450,800,600]}
            raw={'schema_version':'mineru_structured_content/v1','pages':[{'page_idx':0,'items':[paragraph,table]}],'tables':[table]}
            old=safety.build_table_page_safety_receipt(excluded_page_numbers=[1],checked_page_numbers=[1],checked_cell_count=1,minimum_similarity=.1,threshold=.9)
            new=safety.preserve_verified_prose(old,source_path=path,structured_content=raw)
            self.assertEqual(old['contract_version'],'table_page_safety/v1')
            self.assertEqual(len(new['verified_prose']),1)
            parsed=SimpleNamespace(pages=[{'page_no':1,'text':'RAW PAGE'}],text='RAW PAGE',metadata={'structured_content':raw,'table_page_safety':new})
            filtered=safety.filter_parse_result_for_table_page_safety(parsed)
            self.assertEqual(filtered.pages[0]['text'],'') # raw page bypass stays forbidden
            self.assertEqual(filtered.metadata['structured_content']['tables'],[])
            blocks=ir.normalize_mineru_blocks(manifest={'source_file_sha256':hashlib.sha256(path.read_bytes()).hexdigest()},structured_content=filtered.metadata['structured_content'],source_path=path)
            self.assertEqual(len(safety.filter_document_ir_for_table_page_safety({'blocks':blocks},new)['blocks']),1)
            self.assertEqual(safety.filter_document_ir_for_table_page_safety({'blocks':blocks},old)['blocks'],[])
            changed=copy.deepcopy(blocks);changed[0]['text']='Invented statement'
            self.assertEqual(safety.filter_document_ir_for_table_page_safety({'blocks':changed},new)['blocks'],[])
            # Overlap or unknown table geometry cannot recover prose.
            for box in ([80,110,810,170],None):
                bad=copy.deepcopy(raw);bad['tables'][0]['bbox']=box
                self.assertEqual(safety.preserve_verified_prose(old,source_path=path,structured_content=bad),old)

if __name__=='__main__': unittest.main()
