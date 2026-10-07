"""Adopt host-validated encounter issue decisions, never re-match report prose."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

from app.services.common_result_exit_service import submit_result, verify_submission


def checked_report(record_status='partial', basis_status='source_verified'):
    """s4 shape: four verified facts, two delivered bases, eight ledger rows.

    All prose and identities are synthetic; no patient data or live receipts.
    The two partial rows have no fact_ids, as in the observed pre-floor shape.
    """
    facts = [dict(fact_id=f'f{i}', assertion=f'合成病历原文{i}',
        record_evidence_status='verified', record_refs=[dict(source_ref=f'record{i}',
            page_no=i, original_page_url=f'/synthetic/page/{i}', excerpt=f'合成病历原文{i}')])
        for i in range(1, 5)]
    bases = [dict(source_ref=f'src{i}-synthetic', document_name='合成检查指南',
        page_no=9, excerpt=f'合成指南逐字原文{i}', origin_run_id='synthetic-s4') for i in (1, 2)]
    issue = dict(issue_id='I1', problem='检查项与结论：品种不合理；疗程不合理',
        trigger='{fact:f1}', reasoning='依据：《合成检查指南》第9页；原文：合成指南逐字原文1',
        recommendation='请审核；病历事实中部分提及未完整核对',
        fact_ids=[f'f{i}' for i in range(1, 5)], basis_refs=bases if basis_status == 'source_verified' else [],
        basis_status=basis_status, record_evidence_status=record_status)
    ledger = [dict(entry_id=f'drug{i}', name=f'合成药品{i}',
        verdict='partial_checked' if i in (2, 7) else 'not_checked', reason='部分已检查，其余未检查',
        dimensions={}, fact_ids=[], basis_refs=[], basis_status='not_found',
        record_evidence_status='blocked') for i in range(1, 9)]
    return dict(encounter_ref=dict(encounter_id='synthetic-e', version_id='synthetic-v'),
        facts=facts, issues=[issue], ledger=ledger, ledger_status='partial', ledger_missing_entries=[],
        record_reading_contract='skill_loop_v1', analysis_completion='partial',
        unreferenced_issue_count=int(record_status == 'partial'), record_evidence_status=record_status,
        basis_status=basis_status, clinical_review_status='pending_pharmacist_review', gaps=[],
        material_coverage=dict(objects=[dict(entry_id=r['entry_id'], check_status=r['verdict']) for r in ledger]))


class RecordFloorAdoptTests(TestCase):
    def submit(self, report):
        result = dict(status='success', patient_record_report_active=True, output='合成报告正文',
            output_object=report)
        with patch('app.services.common_result_exit_service.apply_evidence_floor',
                   side_effect=AssertionError('patient prose re-matched')), \
             patch('app.services.common_result_exit_service.audit_structured_floor',
                   side_effect=AssertionError('patient object re-matched')), \
             patch('app.services.evidence_floor_service.child_basis',
                   side_effect=AssertionError('patient citation re-matched')):
            return submit_result(result, run_id='synthetic-s4', version=dict(skill_version_id='synthetic-sv',
                skill_config=dict(conclusion_format=dict(label='结论', values=['partial_checked', '不合理']))))

    def test_s4_verified_guidelines_partial_record_has_one_truthful_finding(self):
        report = checked_report()
        result = self.submit(report)
        floor = result['trace']['evidence_floor']
        self.assertEqual(len(floor['findings']), 1)
        finding = floor['findings'][0]
        self.assertEqual(finding['verdict'], '需人工')
        self.assertEqual(finding['gap_reasons'], ['record_evidence_partial'])
        self.assertEqual(finding['review_reasons'], ['病历事实部分未完整核对，需人工核实。'])
        self.assertEqual([b['source_ref'] for b in finding['basis'] if b['kind'] == 'kb'],
                         ['src1-synthetic', 'src2-synthetic'])
        self.assertEqual(result['output_object']['issues'][0]['basis_status'], 'source_verified')
        self.assertNotIn('未在本次运行真实返回', result['output'])
        self.assertTrue(floor['needs_manual'])
        self.assertEqual(result['status'], 'success')
        self.assertTrue(verify_submission(result, run_id='synthetic-s4', version_id='synthetic-sv'))
        self.assertEqual(report, checked_report())  # Caller-owned contract stays intact.

    def test_verified_issue_is_checked_despite_unfinished_ledger(self):
        result = self.submit(checked_report(record_status='verified'))
        floor = result['trace']['evidence_floor']
        self.assertEqual(len(floor['findings']), 1)
        self.assertEqual(floor['findings'][0]['verdict'], '已核对依据')
        self.assertEqual(floor['findings'][0]['gap_reasons'], [])
        self.assertTrue(floor['needs_manual'])  # Completion is separate from issue evidence.

    def test_unverified_and_missing_basis_remain_manual_with_true_reasons(self):
        for state, gap, reason in [('unverified', 'basis_unverified', '指南依据未通过病历报告合同核对，需人工核实。'),
                                   ('not_found', 'basis_not_found', '本次未找到可核对的指南依据，需人工核实。')]:
            with self.subTest(state=state):
                finding = self.submit(checked_report('verified', state))['trace']['evidence_floor']['findings'][0]
                self.assertEqual(finding['verdict'], '需人工')
                self.assertEqual(finding['gap_reasons'], [gap])
                self.assertEqual(finding['review_reasons'], [reason])
                self.assertFalse(any(b['kind'] == 'kb' for b in finding['basis']))

    def test_blocked_record_is_not_mislabeled_as_missing_guideline(self):
        finding = self.submit(checked_report('blocked'))['trace']['evidence_floor']['findings'][0]
        self.assertEqual(finding['verdict'], '需人工')
        self.assertEqual(finding['gap_reasons'], ['record_evidence_unverified'])
        self.assertEqual(finding['review_reasons'], ['病历事实未通过原文核对，需人工核实。'])

    def test_ledger_only_report_generates_no_judgement_items_and_keeps_completion_gate(self):
        report = checked_report()
        report['issues'] = []
        result = self.submit(report)
        self.assertEqual(result['trace']['evidence_floor']['findings'], [])
        self.assertTrue(result['trace']['evidence_floor']['needs_manual'])
        self.assertEqual(result['output_object']['ledger_status'], 'partial')
        self.assertTrue(all(r['verdict'] == 'not_checked' for r in result['output_object']['ledger']))

    def test_complete_verified_report_has_no_manual_gaps_and_does_not_rematch(self):
        report = checked_report('verified')
        report.update(ledger=[], ledger_status='not_applicable', analysis_completion='completed')
        result = self.submit(report)
        self.assertFalse(result['trace']['evidence_floor']['needs_manual'])
        self.assertEqual(result['verification_status'], 'verified')
        self.assertEqual(len(result['trace']['evidence_floor']['findings']), 1)

    def test_issue_basis_cannot_be_borrowed_by_sibling(self):
        report = checked_report('verified')
        sibling = deepcopy(report['issues'][0])
        sibling.update(issue_id='I2', basis_status='not_found', basis_refs=[], problem='另一检查有问题')
        report['issues'].append(sibling)
        findings = self.submit(report)['trace']['evidence_floor']['findings']
        self.assertEqual([f['verdict'] for f in findings], ['已核对依据', '需人工'])
        self.assertEqual(findings[1]['gap_reasons'], ['basis_not_found'])
