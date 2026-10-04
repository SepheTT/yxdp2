"""S5 model-free summary/XLSX contracts, with no services or model calls."""
from tests.support import test_env  # noqa: F401
import unittest
from io import BytesIO
from openpyxl import load_workbook
from pydantic import ValidationError
from app.schemas.skill_runs import BatchCheckCreateRequest
from app.services.batch_check_service import project_item
from app.services.batch_check_export_service import workbook_bytes, text_cell


def report(completion='completed', ledger_status='complete'):
    return {'encounter_ref': {'encounter_id': 'e', 'version_id': 'v'}, 'analysis_completion': completion,
        'ledger_status': ledger_status, 'ledger': [{'entry_id': 'a', 'verdict': 'not_checked'}],
        'ledger_missing_entries': [{'entry_id': 'a'}, {'entry_id': 'b'}, {'entry_id': 'b'}],
        'material_coverage': {'expected_complete': False}, 'record_evidence_status': 'partial',
        'basis_status': 'unverified', 'clinical_review_status': 'pending_pharmacist_review', 'issues': [
            dict(issue_id='I1', problem='=SUM(1,1)', trigger='+trigger', reasoning='@reason', recommendation='-recommend',
                 record_evidence_status='verified', basis_status='source_verified'),
            dict(issue_id='I2', problem='blocked detail', trigger='condition', reasoning='reason', recommendation='review',
                 record_evidence_status='blocked', basis_status='not_found')]}


def item(status='success'):
    return {'item_index': 0, 'encounter_id': 'e', 'version_id': 'v', 'child_run_id': 'c', 'status': status}


class BatchSummaryContracts(unittest.TestCase):
    def test_completion_states_and_execution_status_are_separate(self):
        for completion, expected in [('completed', 'success'), ('partial', 'partial'), ('not_completed', 'not_completed')]:
            result = project_item(item(), {'run_id': 'c', 'status': 'success'}, report(completion))
            self.assertEqual(result['status'], expected)
            self.assertEqual(result['execution_status'], 'success')
            self.assertEqual(result['report_url'], '/skill-runs/c')

    def test_issue_details_blocked_and_missing_ledger_dedup(self):
        result = project_item(item(), {'run_id': 'c', 'status': 'success'}, report())
        self.assertEqual((result['issue_count'], result['blocked_issue_count'], result['not_checked_count']), (1, 1, 2))
        self.assertEqual(result['issues'][0]['recommendation'], '-recommend')
        self.assertEqual(result['issues'][1]['problem'], 'blocked detail')
        self.assertFalse(result['expected_complete'])
        self.assertNotIn('category', result['issues'][0])

    def test_not_applicable_counts_are_separate_in_projection_and_export(self):
        saved=report();saved['ledger'] += [dict(entry_id='na',verdict='not_applicable'),
            dict(entry_id='ok',verdict='no_concern')]
        result=project_item(item(), {'run_id':'c','status':'success'}, saved)
        self.assertEqual((result['not_checked_count'],result['not_applicable_count'],result['checked_ok_count']),(2,1,1))
        book=load_workbook(BytesIO(workbook_bytes(dict(items=[result],counts=dict(not_applicable_count=1,checked_ok_count=1),status='success',unfinished=False))))
        self.assertEqual(book['逐份汇总']['U2'].value,1)
        self.assertEqual(book['逐份汇总']['V2'].value,1)
        self.assertEqual(book['总体计数']['A2'].value,'不适用条目数')

    def test_no_ledger_is_na_and_no_report_is_unknown(self):
        result = project_item(item(), {'run_id': 'c', 'status': 'success'}, report(ledger_status='not_applicable'))
        self.assertIsNone(result['not_checked_count'])
        for status, expected in [('failed', 'failed'), ('pending', 'not_run'), ('running', 'not_run')]:
            result = project_item(item(status), None, None)
            self.assertEqual(result['status'], expected)
            self.assertIsNone(result['issue_count'])
            self.assertIsNone(result['not_checked_count'])
            self.assertIsNone(result['report_url'])

    def test_missing_or_cross_record_report_fails_closed(self):
        self.assertEqual(project_item(item(), {'run_id': 'c', 'status': 'success'}, None)['status'], 'failed')
        wrong = report(); wrong['encounter_ref']['version_id'] = 'other'
        projected = project_item(item(), {'run_id': 'c', 'status': 'success'}, wrong)
        self.assertEqual(projected['status'], 'failed')
        self.assertEqual(projected['issues'], [])

    def test_xlsx_retains_every_record_unknowns_issue_details_and_counts(self):
        rows = [project_item(item(), {'run_id': 'c', 'status': 'success'}, report(), record_label=' =1+1'),
                project_item({**item('pending'), 'item_index': 1}, None, None)]
        book = load_workbook(BytesIO(workbook_bytes({'items': rows, 'counts': {'total': 2, 'not_run': 1}, 'status': 'running', 'unfinished': True})))
        self.assertEqual(book.sheetnames, ['逐份汇总', '总体计数'])
        sheet = book['逐份汇总']
        self.assertEqual(sheet.max_row, 3)
        self.assertEqual(sheet['B2'].value, "' =1+1")
        self.assertEqual(sheet['G2'].value, '/skill-runs/c')
        self.assertIsNone(sheet['H3'].value)
        self.assertIn('blocked detail', sheet['Q2'].value)
        self.assertIn('condition', sheet['R2'].value)
        self.assertEqual(book['总体计数']['B2'].value, 2)
        for row in sheet:
            self.assertFalse(any(c.data_type == 'f' for c in row))

    def test_formula_prefixes_are_escaped(self):
        for text in ['=1', '+1', '-1', '@SUM(A1)', '\t=1', '\r=1', '\n=1', '  =1']:
            self.assertTrue(text_cell(text).startswith("'"))
        self.assertEqual(text_cell('ordinary'), 'ordinary')
        self.assertEqual(text_cell(50), 50)

    def test_api_resource_limit_strict_shapes_and_dedup(self):
        args = dict(skill_id='s', skill_version_id='v', encounters=[{'encounter_id': f'e{n}', 'version_id': f'v{n}'} for n in range(50)])
        self.assertEqual(len(BatchCheckCreateRequest(**args).encounters), 50)
        for resources in [[], args['encounters'] + [{'encounter_id': 'e50', 'version_id': 'v50'}],
                          [args['encounters'][0]] * 2, [{'encounter_id': 'e', 'version_id': 'v', 'user_id': 'admin'}]]:
            with self.assertRaises(ValidationError): BatchCheckCreateRequest(**{**args, 'encounters': resources})
        with self.assertRaises(ValidationError): BatchCheckCreateRequest(**args, is_admin=True)
