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


class OptionalScenarios(unittest.TestCase):
    def setUp(self):
        from app.services.structured_table_result_service import qualify_table_submission
        self.source = dict(source_ref='ref',document_id='doc',document_name='合成资料',page_no=1,
                           origin_run_id='run',excerpt='设备甲每年维护一次。')
        table, floor = qualify_table_submission(dict(columns=['对象'],rows=[dict(cells={'对象':'设备甲'},
            basis=[dict(source_ref='ref',quote=self.source['excerpt'])])]), sources=[self.source],run_id='run',
            reading_progress=[dict(document_id='doc',document_name='合成资料',start_page_no=1,last_delivered_page_no=1,
                next_page_no=None,next_offset=0,complete=True,notice='已读完',scope='document_tail')])
        self.document = dict(run_id='run',status='success',analysis_result=dict(output_object=table,
            artifacts=[dict(path='整理结果.xlsx')],evidence_floor=floor),trace={'knowledge_grounding_audit':{'served_sources':[self.source]}})
        self.identity = dict(encounter_id='encounter',version_id='version')
        self.encounter = dict(run_id='record-run',status='success',analysis_result=dict(patient_record_report={'status':'verified'},
            output_object=dict(encounter_ref=self.identity,facts=[dict(fact_id='f',record_refs=[dict(self.identity,excerpt='合成病历原文')])],
                issues=[dict(fact_ids=['f'],basis_status='source_verified',basis_refs=[dict(source_ref='kb-ref')])],gaps=[])))

    def test_document_rows_completion_progress_and_export(self):
        from scripts.acceptance.platform_live_check import check_document_table, check_document_export
        from app.services.table_review_export_service import structured_workbook_bytes
        table, artifact = check_document_table(self.document,['doc'])
        self.assertEqual(artifact['path'],'整理结果.xlsx')
        check_document_export(structured_workbook_bytes(table),table)
        for change in ('status','completion','progress','quote','identity','floor','export'):
            data=deepcopy(self.document); table=data['analysis_result']['output_object']
            if change=='status': data['status']='failed'
            if change=='completion': del table['completion']['notice']
            if change=='progress': table['reading_progress'][0]['document_id']='other'
            if change=='quote': data['trace']['knowledge_grounding_audit']['served_sources'][0]['excerpt']='另一段原文'
            if change=='identity': data['trace']['knowledge_grounding_audit']['served_sources'][0]['origin_run_id']='other-run'
            if change=='floor': data['analysis_result']['evidence_floor']['findings'][0]['basis']=[]
            if change=='export': data['analysis_result']['artifacts']=[]
            with self.subTest(change=change),self.assertRaises(CheckFailed): check_document_table(data,['doc'])

    def test_manual_row_and_partial_completion_require_reasons(self):
        from scripts.acceptance.platform_live_check import check_document_table
        data=deepcopy(self.document);table=data['analysis_result']['output_object']; finding=data['analysis_result']['evidence_floor']['findings'][0]
        table['rows'][0].update(status='需人工',basis=[],review_reasons=['未交付原文'])
        finding.update(verdict='需人工',basis=[],review_reasons=['未交付原文'])
        check_document_table(data,['doc'])
        table['completion'].update(status='partial',reason=None,notice='')
        with self.assertRaises(CheckFailed):check_document_table(data,['doc'])

    def test_encounter_verified_or_manual_with_real_reason_and_no_identity_mix(self):
        from scripts.acceptance.platform_live_check import check_encounter
        check_encounter(self.encounter,self.identity)
        manual=deepcopy(self.encounter);issue=manual['analysis_result']['output_object']['issues'][0]
        issue.update(basis_status='unverified',evidence_floor_verdict='需人工',basis_rejections=[{'reason':'quote_not_delivered'}])
        check_encounter(manual,self.identity)
        for change in ('status','identity','ref','basis','reason','fact','audit'):
            data=deepcopy(self.encounter);report=data['analysis_result']['output_object']
            if change=='status':data['status']='failed'
            if change=='identity':report['encounter_ref']['version_id']='other'
            if change=='ref':report['facts'][0]['record_refs'][0]['encounter_id']='other'
            if change=='basis':report['issues'][0]['basis_refs']=[]
            if change=='reason':report['issues'][0]['basis_status']='not_found'
            if change=='fact':report['issues'][0]['fact_ids']=['other']
            if change=='audit':del data['analysis_result']['patient_record_report']
            with self.subTest(change=change),self.assertRaises(CheckFailed):check_encounter(data,self.identity)

    def test_missing_optional_configuration_skips_without_api(self):
        from unittest.mock import Mock
        from pathlib import Path
        from scripts.acceptance.platform_live_check import run_optional_checks
        api=Mock();results=[];checks=Mock()
        run_optional_checks(api,{},checks,results,{},Path('/tmp/unused.json'))
        self.assertEqual([r['状态'] for r in results],['跳过','跳过'])
        api.request.assert_not_called();checks.assert_not_called()

    def test_optional_driver_uses_mock_api_and_host_export_download(self):
        from unittest.mock import Mock
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from app.services.table_review_export_service import structured_workbook_bytes
        from scripts.acceptance.platform_live_check import run_optional_checks
        api=Mock();api.wait.side_effect=[self.document,self.encounter]
        api.request.side_effect=[{'run_id':'run'},structured_workbook_bytes(self.document['analysis_result']['output_object']),{'run_id':'record-run'}]
        cfg={'document_table':{'run':{'skill_id':'organize','skill_version_id':'published'},'document_ids':['doc']},
             'encounter_check':{'run':{'skill_id':'record','skill_version_id':'published','general_input':{'record':self.identity}},'encounter_ref':self.identity}}
        results=[];ids={}
        def check(name, callback):
            callback();results.append({'检查':name,'状态':'通过'})
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'result.json';run_optional_checks(api,cfg,check,results,ids,path)
            self.assertTrue(path.with_suffix('.document-table.xlsx').exists())
        self.assertEqual(len(results),2);self.assertEqual(len(ids),2)
        self.assertIn('/chat/artifacts/run/',api.request.call_args_list[1].args[1])
