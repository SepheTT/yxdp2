"""Presentation regressions only. Synthetic reports; no model or business DB writes."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import unittest
from unittest.mock import MagicMock, patch

from app.services import skill_result_view_service as views
from app.services.check_result_completion import derive
from app.services.runtime_limits import pending_reason, retry_block_reason
from tests.unit.test_check_result_completion import check_report
from tests.unit.test_skill_result_view_pg import arranged


class ResultUXTests(unittest.TestCase):
    def project(self, codes, profile='encounter_batch_v1', author=None):
        report = check_report(codes)
        child = dict(run_id='synthetic', status='success', legacy_complete=True,
            output_object_json=json.dumps(report), author_result_json=json.dumps(author) if author else None)
        row = views._row(dict(profile=profile, item_index=0, status='success'), child, [], label='合成对象')
        return views.project_batch_row(row)

    def test_check_conclusion_uses_same_bucket_for_all_four_results(self):
        for codes, bucket, word in [(['issue','manual_required','not_checked'],'problem','有问题'),
                (['manual_required','not_checked'],'manual','需人工核对'),
                (['not_checked'],'not_finished','未完成'), (['no_concern'],'clear','未见问题')]:
            with self.subTest(codes=codes):
                row = self.project(codes)
                self.assertEqual((row['bucket'],row['display']), (bucket,word))
                self.assertEqual(views.row_bucket(row),bucket)
                if 'not_checked' in codes:
                    self.assertIn('1 项未完成',row['summary'])

    def test_author_word_and_legacy_table_verdict_stay_their_own(self):
        self.assertEqual(self.project(['manual_required'], author=arranged('合理','作者原文'))['display'],'合理')
        row=views._raw_row(dict(profile='user_table_review/v1',item_index=0,status='success',legacy_verdict='不合理',legacy_problems='[]'),
            dict(status='success'),[],label='合成对象')
        self.assertEqual(views.project_batch_row(row)['display'],'不合理')
        self.assertFalse(row.get('is_check_result'))

    def test_unledgered_question_result_keeps_completed_instead_of_claiming_normal(self):
        report=dict(encounter_ref=dict(encounter_id='e',version_id='v'),facts=[],issues=[],
            ledger_status='not_applicable',analysis_completion='completed',material_coverage=dict(question_scoped=True))
        child=dict(status='success',legacy_complete=True,output_object_json=json.dumps(report))
        row=views.project_batch_row(views._row(dict(profile='encounter_batch_v1',item_index=0,status='success'),child,[],label='合成对象'))
        self.assertEqual(row['display'],'已完成')
        self.assertFalse(row['is_check_result'])
        self.assertFalse(row['result_completion']['can_claim_clear'])

    def test_rejected_reasons_are_host_owned_grouped_and_never_mutate_answers(self):
        report=check_report(['not_checked']*3)
        for item in report['items']:
            item.update(gap_reasons=['object_or_evidence_role_mismatch'],reason='原回答的推理文字')
        report['items'][2]['gap_reasons'].append('invalid_basis_claim')
        before=deepcopy(report)
        c=derive(report,status='success')
        self.assertEqual(c['unfinished_reasons'],[dict(reason='回答引用的原文与本条不符，未采用',count=3)])
        row=views.project_batch_row(dict(state='legacy',display='未见问题',is_check_result=True,result_completion=c))
        self.assertEqual(row['summary'],'3 项未完成：回答引用的原文与本条不符，未采用')
        self.assertNotIn('推理',row['summary'])
        self.assertEqual(report,before)
        for code,word in [('invalid_basis_claim','出处说明不完整'),('source_ref_unknown_or_unsent','出处未找到'),
                          ('packet_single_object_capacity_blocked','资料太多'),('new_unknown_failure','尚未形成可用')]:
            self.assertIn(word,pending_reason(dict(conclusion_code='not_checked',gap_reasons=[code],reason='不得用作失败原因')))

    def test_capacity_is_not_retryable_but_interruption_and_rejection_are(self):
        from app.services.user_table_review import unfinished_saved_item, table_retry_block_reason
        from app.services.batch_check_service import _decorate_item_completion
        for code,blocked in [('packet_single_object_capacity_blocked',True),('input_cap',True),
                             ('time_cap',False),('cumulative_input_cap',False),('cancelled',False),
                             ('object_or_evidence_role_mismatch',False)]:
            report=check_report(['not_checked']);report['items'][0]['gap_reasons']=[code]
            saved=dict(status='success',result_json=json.dumps(dict(result=dict(check_items_report=report))))
            self.assertEqual(bool(table_retry_block_reason(saved)),blocked,code)
            self.assertEqual(unfinished_saved_item(saved),not blocked,code)
            self.assertEqual(bool(retry_block_reason(report)),blocked,code)
            result=_decorate_item_completion(dict(report_url='/synthetic'),dict(status='success'),dict(status='success'),report)
            self.assertEqual(result['retry_available'],not blocked,code)
        # Preserve the old unledgered loop's retry contract.
        self.assertIsNone(retry_block_reason(dict(completion=dict(stop_reason='input_cap'))))

    def test_old_finished_batch_without_a_report_can_generate_without_dispatch_on_read(self):
        from app.services import batch_report_service as reports
        parent = dict(run_id='synthetic', status='success', user_id='owner')
        with patch.object(reports, '_parent', return_value=(parent, {}, 'encounter_batch_v1')), \
                patch('app.services.report_blueprint_batch.check_access'), \
                patch.object(reports, 'fetch_one', return_value=None), \
                patch.object(reports, 'execute') as write:
            result = reports.get_report(MagicMock(), 'synthetic', user_id='owner', role='member')
            self.assertEqual(result['failure_code'], 'not_requested')
            self.assertEqual(result['report_kind'], 'blueprint')
            self.assertTrue(result['can_generate'])
            self.assertIsNone(result['docx_path'])
            write.assert_called_once()
            self.assertTrue(write.call_args.args[1].lstrip().startswith('UPDATE batch_reports'))
