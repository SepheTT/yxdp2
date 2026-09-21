import copy
import json
from pathlib import Path
import unittest
from unittest.mock import patch
from app.services.document_table_result_service import table_plan, initial_segments, validate_selection
from app.services.document_source_reading_service import DocumentSourceReadingError
from app.services.agent_controlled_excerpt_tool_service import _validate_args, AgentControlledExcerptToolError
from app.services import source_read_lifecycle_service as life

FIXTURE=Path(__file__).parents[1]/'fixtures/table-result-ppi.json'

class TableResultTests(unittest.TestCase):
    def setUp(self):
        self.f=json.loads(FIXTURE.read_text());self.ir=self.f['ir'];self.pr=self.f['projection']
        self.tid=self.ir['tables'][0]['table_id']
        self.selection={'unit_ref':'unit:seed','column':'GERD','equals':'+','output_column':'质子泵抑制剂\\适应证'}
    def plan(self):return table_plan(self.ir,self.pr,self.tid,self.selection)
    def test_real_table_matches_six_rows_including_last(self):
        p=self.plan();self.assertEqual(['奥美拉唑','兰索拉唑','泮托拉唑','雷贝拉唑','艾司奥美拉唑','艾普拉唑'],[m['label'] for m in p['matches']])
        self.assertEqual(7,len(p['row_ids']))
    def test_complete_delivery_own_refs_no_header_as_row(self):
        p=self.plan();units=[{'chunk_id':c['chunk_id'],'candidate_id':f'unit:{i}','text':'\n'.join(p['footnotes'])} for i,c in enumerate(p['chunks'])]
        with self.assertRaises(DocumentSourceReadingError):initial_segments(p,units)
        p['complete']=True;ss=initial_segments(p,units)
        self.assertEqual([4,2,1],[len(s['evidence_refs']) for s in ss]);self.assertNotIn('unit:0',[r for s in ss for r in s['evidence_refs']])
        for omitted in range(len(units)):
            with self.assertRaises(DocumentSourceReadingError):initial_segments(p,units[:omitted]+units[omitted+1:])
    def test_nonmedical_same_display_identity_and_blank(self):
        t=self.ir['tables'][0];labels=['设备','可外借','其他1','其他2','其他3','其他4']
        names=['投影仪','同名设备','同名设备','空值设备','不可外借设备','备用设备']
        vals=['是','是','是','','否','否'];cells={c['cell_id']:c for c in self.ir['table_cells']}
        for slot in t['slot_map']:
            r,c=slot['row_index'],slot['column_index']
            if r==1:slot['text']=labels[c-1]
            elif c==1:slot['text']=names[r-2]
            elif c==2:slot['text']=vals[r-2];slot['cell_value_state']='source_value' if slot['text'] else 'source_blank'
            cells[slot['cell_id']]['text']=slot['text']
        self.selection.update(column='可外借',equals='是',output_column='设备')
        p=self.plan();self.assertEqual(['投影仪','同名设备','同名设备'],[m['label'] for m in p['matches']]);self.assertEqual(3,len(set(m['row_id'] for m in p['matches'])))
    def test_bad_members_columns_versions_and_merges(self):
        mutations=[lambda: self.ir['tables'][0]['row_ids'].pop(),lambda: self.ir['table_rows'].pop(),
          lambda: self.ir['table_rows'].append(self.ir['table_rows'][0]),
          lambda: self.selection.update(column='not-a-column'),
          lambda: self.pr['chunks'][1].update(parse_run_id='other'),
          lambda: self.pr['chunks'].pop(1),
          lambda: self.ir['tables'][0]['slot_map'][6].update(rowspan=2),
          lambda: self.ir['table_cells'][0].update(text='changed')]
        for index,mutate in enumerate(mutations):
            with self.subTest(index=index):
                self.setUp();mutate()
                with self.assertRaises(DocumentSourceReadingError):self.plan()
    def test_illegal_conditions_and_old_contract(self):
        for value in ({}, {**self.selection,'sql':'x'}, {**self.selection,'equals':''}, {**self.selection,'equals':True}):
            with self.assertRaises(DocumentSourceReadingError):validate_selection(value)
        args={'action':'explain','table_filter':self.selection}
        kwargs=dict(typed_action_fields=True,unified_read_ref=True,limited_explanation=True)
        with self.assertRaises(AgentControlledExcerptToolError):_validate_args(args,{'explain'},**kwargs)
        self.assertEqual('explain',_validate_args(args,{'explain'},table_result=True,**kwargs)[0])
        with self.assertRaises(AgentControlledExcerptToolError):_validate_args({**args,'explanation_segments':[]},{'explain'},table_result=True,**kwargs)
    def test_explain_read_has_unknown_consumption_protection(self):
        row={'tool_name':'document_source_quote','frozen_target_json':{life.KEY:life.VERSION},'args_json':{'action':'explain','table_filter':self.selection}}
        self.assertTrue(life.protected(row));row['args_json']={'action':'explain','explanation_segments':[]};self.assertFalse(life.protected(row))

if __name__=='__main__':unittest.main()
