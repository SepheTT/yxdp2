"""Offline structural guarantees; no semantic model verdicts are asserted."""
import copy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from app.services.source_qa_contract import VERSION, LEGACY_VERSION, freeze, digest, validate_frozen, display_result
from app.services.source_qa_service import model_sources
from app.services.document_table_result_service import table_plan
from app.services.document_source_reading_service import DocumentSourceReadingError


class SourceStructureTests(unittest.TestCase):
    def test_old_freeze_and_unknown_version(self):
        new = freeze(question='q',actor='u',session_id='s',context={},history=[],scope={})
        for version in (VERSION, LEGACY_VERSION):
            f = dict(new)
            if version == LEGACY_VERSION:
                f.pop('self_contained_policy')
                f.pop('model_view_policy')
                f.pop('supplement_input_policy')
                f.pop('parent_sibling_policy')
                f.pop('answer_fidelity_policy')
                f.pop('caption_navigation_policy')
                f.pop('figure_text_policy')
                f.pop('section_context_policy')
                f.pop('table_group_policy')
                f.pop('whole_document_policy')
                f.pop('whole_document_scope_policy')
                f.pop('whole_document_max_bytes')
                f.pop('whole_document_max_input_bytes')
            f['version']=version; f.pop('hash',None); f['hash']=digest(f)
            validate_frozen(f)
        f = dict(new)
        f['version']='source-qa/future'; f.pop('hash'); f['hash']=digest(f)
        with self.assertRaises(ValueError): validate_frozen(f)

    def test_identity_mapping_not_position_and_own_unicode_text(self):
        def unit(i, text):
            return dict(candidate_id='u'+str(i),doc_id='d',doc_title='文档',page_no=i,paragraph_id='p'+str(i),
                text=text,chunk_id='c'+str(i),parse_run_id='p',projection_id='v',source_type='paragraph')
        sources={'S1':unit(1,'前页\n“引文”\\'), 'S2':unit(2,'续页条件😀')}
        sources['S1']['reading_group']={'citable':False,'members':[{'chunk_id':'c1'},{'chunk_id':'c2'}]}
        with patch('app.services.agent_controlled_excerpt_tool_service._public_units',return_value=[{'unit_ref':'u2','text':'wrong joined'}, {'unit_ref':'u1'}]):
            visible=model_sources(sources,VERSION)
        self.assertEqual([v['citation'] for v in visible],['S1','S2'])
        self.assertEqual([v['text'] for v in visible],[v['text'] for v in sources.values()])
        self.assertFalse(visible[0]['reading_group']['citable'])
        for projection in ([{'unit_ref':'u1'}],[{'unit_ref':'u1'},{'unit_ref':'u1'}],[{'unit_ref':'unknown'}]):
            with patch('app.services.agent_controlled_excerpt_tool_service._public_units',return_value=projection):
                with self.assertRaises(ValueError):model_sources(sources,VERSION)

    def test_real_projection_own_text(self):
        sources={f'S{i}':dict(candidate_id=f'u{i}',doc_id='d',doc_title='文档',page_no=i,paragraph_id=f'p{i}',
            text=text,chunk_id=f'c{i}',parse_run_id='p',projection_id='v',source_type='paragraph')
            for i,text in enumerate(['第一段','第二段条件'],1)}
        self.assertEqual([u['text'] for u in model_sources(sources,VERSION)],['第一段','第二段条件'])

    def test_structure_plan_without_model_filter_keeps_all_members(self):
        f=json.loads((Path(__file__).parents[1]/'fixtures/table-result-ppi.json').read_text())
        tid=f['ir']['tables'][0]['table_id']
        plan=table_plan(f['ir'],f['projection'],tid,None)
        self.assertEqual(len(plan['chunks']),7)
        self.assertIsNone(plan['selection'])
        self.assertEqual(plan['matches'],[])
        self.assertNotIn('complete',plan) # Presence in IR is not delivery.
        broken=copy.deepcopy(f);broken['projection']['chunks'].pop(1)
        with self.assertRaises(DocumentSourceReadingError):table_plan(broken['ir'],broken['projection'],tid,None)

    def test_scope_status_does_not_claim_review_or_poison_unrelated_answer(self):
        sources={'S1':{'doc_id':'d','parse_run_id':'p','projection_id':'v','text':'private','structural_ref':{'table_id':'t'}}}
        trace={'reads':[{'kind':'table','document_id':'d','parse_run_id':'p','projection_id':'v','table_id':'t','complete':False,'delivered_rows':2,'expected_rows':7}]}
        def view(ids):return display_result(version=VERSION,turn_id='x',result={'status':'success','source_ids':ids,'completeness':'answered'},sources=sources,traces=[trace])
        self.assertEqual(view([])['display']['answer_scope']['host_gaps'],[])
        v=view(['S1']);self.assertEqual(len(v['display']['answer_scope']['host_gaps']),1)
        self.assertEqual(v['display']['execution'],'generated');self.assertEqual(v['display']['verification'],'not_performed')
        self.assertNotIn('private',json.dumps(v))

if __name__=='__main__':unittest.main()
