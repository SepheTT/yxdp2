"""S5 model-free summary/XLSX contracts, with no services or model calls."""
from tests.support import test_env  # noqa: F401
import unittest
from unittest.mock import patch
import copy
from io import BytesIO
from openpyxl import load_workbook
from pydantic import ValidationError
from app.schemas.skill_runs import BATCH_OBJECT_MAX, BatchCheckCreateRequest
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
    def test_fixed_preparation_pending_counts_are_distinct_from_scope_uncertainty(self):
        projected = project_item(item(), {'run_id': 'c', 'status': 'success'}, report())
        projected.update(checked_object_count=0, scope_unconfirmed_count=0,
                         preparation_pending_objects=1, preparation_pending_pairs=2)
        counts = {key: projected[key] for key in ('preparation_pending_objects', 'preparation_pending_pairs')}
        book = load_workbook(BytesIO(workbook_bytes(dict(items=[projected], counts=counts,
                                                         status='success', unfinished=False))))
        headers, values = list(book['逐份汇总'].values)[:2]
        cells = dict(zip(headers, values))
        self.assertEqual([cells[key] for key in ('范围待确认', '计算待核对象', '计算待核检查项')], [0, 1, 2])
        totals = dict(book['总体计数'].values)
        self.assertEqual([totals[key] for key in ('计算待核对象', '计算待核检查项')], [1, 2])

    def test_packet_v2_unknown_and_excluded_candidates_have_no_check_items(self):
        from app.services import packet_layered_evidence, packet_target_selection
        from tests.unit.test_packet_target_selection import fixture

        snapshot, declaration, classified = fixture(states=('member', *('unknown',) * 8, 'non_member'))
        receipt = packet_target_selection.build_receipt(snapshot, declaration, classified)
        saved, _ = packet_layered_evidence.report(snapshot, {}, {}, metadata={'preparation_coverage': {'target_selection': receipt}})
        record = dict(item(), **saved['encounter_ref'])
        with patch('app.services.common_result_exit_service.verify_submission', return_value=True):
            projected = project_item(record, {'run_id': 'c', 'status': 'success'}, saved)
        self.assertEqual([projected[k] for k in ('checked_object_count', 'scope_unconfirmed_count',
                         'checked_ok_count', 'not_applicable_count', 'not_checked_count', 'expected_complete')],
                         [0, 8, 0, 0, 1, False])
        book = load_workbook(BytesIO(workbook_bytes(dict(items=[projected], counts={}, status='success', unfinished=False))))
        headers, values = list(book['逐份汇总'].values)[:2]
        cells = dict(zip(headers, values))
        self.assertEqual([cells[k] for k in ('已检查的对象', '范围待确认', '范围是否确定',
                         '未见可疑条目数', '不适用条目数')], [0, 8, '范围未全确定', 0, 0])

    def test_packet_v1_counts_completed_checks_on_scope_unknown_objects(self):
        from types import SimpleNamespace
        from app.services import packet_layered_evidence as layered, packet_target_selection as target, packet_v2_input
        from tests.support import packet_v2 as sample
        from tests.unit.test_packet_target_selection import fixture

        snapshot, declaration, classified = fixture(states=('member', 'unknown', 'unknown', 'non_member'))
        receipt = target.build_receipt(snapshot, declaration, classified, schema_version=target.LEGACY_SCHEMA)
        rows = [obj['members'][0] for obj in snapshot['objects']]
        checked_pairs = [('o2', 'c1'), ('o3', 'c1')]
        preparation = dict(sample.preparation(rows), target_selection=receipt)
        request = packet_v2_input.request(sample.frozen(sample.version(1)), snapshot, preparation, checked_pairs)
        acc = SimpleNamespace(item_snapshot=snapshot,
                              item_input=SimpleNamespace(packet_sent_requests={request['request_id']}))
        qualified, findings = {}, {}
        for pair, label, scope in zip(checked_pairs, ('正常', '不适用'), ('applicable', 'excluded')):
            answer = sample.answer(*pair, label=label, scope=scope)
            qualified[pair], findings[pair] = layered.qualify(acc, {'packet_v2_raw': answer}, request)
        saved, _ = layered.report(snapshot, qualified, findings,
                                  metadata={'preparation_coverage': {'target_selection': receipt}})
        with patch('app.services.common_result_exit_service.verify_submission', return_value=True):
            projected = project_item(dict(item(), **saved['encounter_ref']), {'run_id': 'c', 'status': 'success'}, saved)
        self.assertEqual([projected[k] for k in ('checked_object_count', 'scope_unconfirmed_count',
                         'checked_ok_count', 'not_applicable_count', 'not_checked_count', 'expected_complete')],
                         [2, 2, 1, 1, 1, False])

    def test_role_reaches_packet_and_legacy_excel_cells(self):
        from app.services.table_review_export_service import workbook_bytes as table_workbook
        packet = dict(schema_version='check_items/v1', items=[], completion=dict(
            status='complete', expected_pairs=0, addressed_pairs=0, resolved_pairs=0,
            model_submitted_pairs=0, host_missing_pairs=0, stop_reason=None))
        member = load_workbook(BytesIO(table_workbook(packet, technical=False)))
        admin = load_workbook(BytesIO(table_workbook(packet, technical=True)))
        self.assertIn('原文依据', member.sheetnames)
        self.assertNotIn('技术详情', member.sheetnames)
        self.assertIn('技术详情', admin.sheetnames)
        record = project_item(item(), {'run_id': 'c', 'status': 'success'}, report())
        record.update(schema_version='check_items/v1', check_items=[], completion=packet['completion'])
        member_batch = load_workbook(BytesIO(workbook_bytes(dict(items=[record], counts={}, status='success',
                                                                 unfinished=False), technical=False)))
        self.assertTrue(any(name.endswith('原文依据') for name in member_batch.sheetnames))
        self.assertFalse(any('技术详情' in name for name in member_batch.sheetnames))
        legacy = dict(kind='user_table_review/v1', items=[dict(item_index=0, row_indices=[1],
            tool_calls=[{'secret': 'synthetic-tool'}], deliveries=[{'secret': 'synthetic-delivery'}])])
        member = load_workbook(BytesIO(table_workbook(legacy, technical=False)))
        admin = load_workbook(BytesIO(table_workbook(legacy, technical=True)))
        self.assertNotIn('技术明细', member.sheetnames)
        self.assertNotIn('synthetic-tool', repr([list(sheet.values) for sheet in member]))
        self.assertIn('synthetic-delivery', repr(list(admin['技术明细'].values)))
        from app.services.run_artifact_service import _legacy_workbook_has_diagnostics, resolve_accessible_artifact_path
        member_file = BytesIO(table_workbook(legacy, technical=False))
        admin_file = BytesIO(table_workbook(legacy, technical=True))
        self.assertFalse(_legacy_workbook_has_diagnostics(member_file))
        self.assertTrue(_legacy_workbook_has_diagnostics(admin_file))
        with patch('app.services.run_artifact_service.ensure_run_read_access'):
            with self.assertRaisesRegex(ValueError, 'ARTIFACT_ACCESS_DENIED'):
                resolve_accessible_artifact_path(None, run_id='r', user_id='m', role='member',
                                                 artifact_path='exports//batch-admin-sample.xlsx')
    def test_notes_do_not_change_counts_and_are_exported_separately(self):
        saved = report()
        baseline = project_item(item(), {'run_id': 'c', 'status': 'success'}, saved)
        saved['summary_notes'] = [dict(text='缺少体重，剂量无法核对', fact_ids=[], unverified_fact_ids=[]),
            dict(issue=dict(problem='历史无对象说明', trigger='', reasoning='', recommendation='补资料'))]
        projected = project_item(item(), {'run_id': 'c', 'status': 'success'}, saved)
        for key in ('issue_count', 'blocked_issue_count', 'not_checked_count', 'status'):
            self.assertEqual(projected[key], baseline[key])
        self.assertEqual(projected['summary_notes'], ['缺少体重，剂量无法核对', '历史无对象说明；补资料'])
        book = load_workbook(BytesIO(workbook_bytes(dict(items=[projected], counts=dict(issue_count=1), status='success', unfinished=False))))
        self.assertEqual(book['逐份汇总']['X1'].value, '摘要说明（不计问题）')
        self.assertIn('缺少体重，剂量无法核对', book['逐份汇总']['X2'].value)
        self.assertEqual(book['逐份汇总']['H2'].value, 1)

    def test_persisted_lock_failure_has_safe_retry_reason_in_summary_and_export(self):
        child = dict(run_id='c', status='failed', error_text='tool runtime failed: PATIENT_RECORD_MATERIAL_LOCK_TIMEOUT: private details')
        result = project_item(item('failed'), child, None)
        self.assertEqual(result['error_code'], 'PATIENT_RECORD_MATERIAL_LOCK_TIMEOUT')
        self.assertEqual(result['safe_reason'], '病历正在被系统整理/占用，请稍后重试')
        self.assertIsNone(result['not_checked_count'])
        self.assertIsNone(result['class_confirmation_count'])
        book = load_workbook(BytesIO(workbook_bytes(dict(items=[result], counts=dict(failed=1), status='success', unfinished=False))))
        self.assertEqual(book['逐份汇总']['P2'].value, result['safe_reason'])
        self.assertNotIn('private details', str(list(book['逐份汇总'].values)))

    def test_class_confirmation_separate_count_and_export_column(self):
        saved = report('partial')
        saved['ledger'].append(dict(entry_id='class', verdict='class_confirmation_required', reason='无法确定药物类别'))
        result = project_item(item(), {'run_id':'c','status':'success'}, saved)
        self.assertEqual(result['not_checked_count'], 2)
        self.assertEqual(result['class_confirmation_count'], 1)
        book = load_workbook(BytesIO(workbook_bytes(dict(items=[result], counts=dict(class_confirmation_count=1), status='success', unfinished=False))))
        self.assertEqual(book['逐份汇总']['W1'].value, '需人工确认药物类别条目数')
        self.assertEqual(book['逐份汇总']['W2'].value, 1)
        self.assertEqual(book['总体计数']['A2'].value, '需人工确认药物类别条目数')

    def test_complete_all_na_ledger_is_finished_but_missing_delivery_is_not(self):
        saved = report('not_completed')
        saved.update(issues=[], ledger=[{'entry_id': str(i), 'verdict': 'not_applicable'} for i in range(21)],
            ledger_missing_entries=[], material_coverage=dict(expected_count=21, delivered_count=21,
                pending_count=0, expected_complete=True))
        # Historical host annotation may still carry unrelated material gaps.
        saved['gaps'] = [{'code': 'coverage_incomplete', 'detail': '未形成治疗用药检查结论'}]
        result = project_item(item(), {'run_id': 'c', 'status': 'success'}, saved)
        self.assertEqual(result['status'], 'not_applicable')
        self.assertEqual(result['analysis_completion'], 'not_completed')
        self.assertEqual((result['not_checked_count'], result['issue_count'], result['not_applicable_count']), (0, 0, 21))
        excel = load_workbook(BytesIO(workbook_bytes(dict(items=[result], counts=dict(not_applicable=1,
            not_completed=0), status='success', unfinished=False))))
        self.assertEqual(excel['逐份汇总']['E2'].value, '无相关用药/不适用（检查已完成）')
        self.assertEqual(result['result_completion']['state'], 'complete')
        self.assertEqual(excel['总体计数']['B2'].value, 1)
        for mutate in (
            lambda r: r['ledger'][0].update(verdict='not_checked', reason='未检查：材料未交付'),
            lambda r: r['material_coverage'].update(expected_complete=False),
            lambda r: r['material_coverage'].update(delivered_count=0, pending_count=21),
            lambda r: r['ledger_missing_entries'].append({'entry_id': 'missing'}),
            lambda r: r.update(issues=report()['issues']),
            lambda r: r.update(ledger=[]),
            lambda r: r.update(ledger_status='partial'),
            lambda r: r['ledger'].append(r['ledger'][0]),
        ):
            negative = copy.deepcopy(saved); mutate(negative)
            self.assertEqual(project_item(item(), {'run_id': 'c', 'status': 'success'}, negative)['status'], 'not_completed')
        unchecked = copy.deepcopy(saved)
        unchecked['ledger'] = [{'entry_id': str(i), 'verdict': 'not_checked', 'reason': '未检查：材料未交付'} for i in range(16)]
        unchecked['material_coverage'] = dict(expected_count=16, delivered_count=0, pending_count=16, expected_complete=False)
        self.assertEqual(project_item(item(), {'run_id': 'c', 'status': 'success'}, unchecked)['not_checked_count'], 16)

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
        self.assertEqual(book.sheetnames, ['逐份汇总', '总体计数', '未完成范围', '工具与引用', '检查完成情况'])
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
        long_value = text_cell('甲' * 40000)
        self.assertEqual(len(long_value), 32767)
        self.assertTrue(long_value.endswith('完整内容见运行详情）'))
        self.assertEqual(text_cell(50), 50)

    def test_api_resource_limit_strict_shapes_and_dedup(self):
        args = dict(skill_id='s', skill_version_id='v', encounters=[{'encounter_id': f'e{n}', 'version_id': f'v{n}'} for n in range(BATCH_OBJECT_MAX)])
        self.assertEqual(len(BatchCheckCreateRequest(**args).encounters), BATCH_OBJECT_MAX)
        for resources in [[], args['encounters'] + [{'encounter_id': 'over', 'version_id': 'over'}],
                          [args['encounters'][0]] * 2, [{'encounter_id': 'e', 'version_id': 'v', 'user_id': 'admin'}]]:
            with self.assertRaises(ValidationError): BatchCheckCreateRequest(**{**args, 'encounters': resources})
        with self.assertRaises(ValidationError): BatchCheckCreateRequest(**args, is_admin=True)
