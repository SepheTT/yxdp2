"""Negative live-check validator contracts; no API or provider calls."""
from copy import deepcopy
from io import BytesIO
import unittest
from openpyxl import Workbook
from scripts.acceptance.platform_live_check import CheckFailed, check_export, check_single, check_table


class LiveValidators(unittest.TestCase):
    def setUp(self):
        self.floor = {'schema_version':'evidence_floor/v1', 'findings':[
            {'verdict':'已核对依据', 'require':'source_text', 'basis':[{'kind':'kb', 'quote':'设备原文', 'source_ref':'child-ref'}],
             'gap_reasons':[], 'review_reasons':[], 'rejected_citations':[]}], 'original_output':'总体结论：合理'}
        self.detail = {'status':'success', 'analysis_result':{'output':'总体结论：合理'},
                       'trace':{'evidence_floor':self.floor, 'tool_calls':[{'tool':'search_skill_kb'}]}}

    def test_single_rejects_empty_mock_missing_audit_and_forged_citation(self):
        check_single(self.detail)
        for change in ('empty', 'mock', 'floor', 'tools', 'forged'):
            data = deepcopy(self.detail)
            if change == 'empty':
                data['analysis_result']['output']=' '; data['trace']['evidence_floor']['original_output']=' '
            if change == 'mock': data['analysis_result']['output']='[mock] text'
            if change == 'floor': del data['trace']['evidence_floor']
            if change == 'tools': data['trace']['tool_calls']=[]
            if change == 'forged': data['trace']['evidence_floor']['findings'][0]['rejected_citations']=[{'reason':'citation_rejected'}]
            with self.subTest(change=change), self.assertRaises(CheckFailed): check_single(data)

    def test_table_rejects_wrong_group_empty_conclusion_and_changed_child_basis(self):
        projected = dict(deepcopy(self.floor['findings'][0]), floor_verdict='已核对依据')
        summary = {'kind':'user_table_review/v1','items':[{'row_indices':[2,3], 'execution_status':'success',
            'child_run':{'run_id':'child','evidence_floor':self.floor},
            'result':{'child_run_id':'child','evidence_authority':'child_evidence_floor',
                      'extracted_conclusion':['合理'], 'findings':[projected]}}]}
        check_table(summary, {'child':self.detail}, [[2,3]])
        for change in ('group','conclusion','basis','authority'):
            data=deepcopy(summary)
            if change=='group': data['items'][0]['row_indices']=[2]
            if change=='conclusion': data['items'][0]['result']['extracted_conclusion']=[]
            if change=='basis': data['items'][0]['result']['findings'][0]['basis'][0]['quote']='伪造'
            if change=='authority': data['items'][0]['result']['evidence_authority']='parent'
            with self.subTest(change=change), self.assertRaises(CheckFailed): check_table(data, {'child':self.detail}, [[2,3]])

    def test_export_rejects_english_header_json_and_unopenable_content(self):
        def book(header, value):
            wb=Workbook(); wb.active.append([header]); wb.active.append([value]); out=BytesIO(); wb.save(out); return out.getvalue()
        check_export(book('结论','合理'))
        for raw in (book('verdict','合理'),book('结论','{"verdict":"ok"}'),
                    book('结论','{"verdict":"截断'),book('结论',"'{\"verdict\":\"截断")):
            with self.assertRaises(CheckFailed): check_export(raw)
        with self.assertRaises(Exception): check_export(b'not an xlsx')
