from tests.support import test_env  # noqa: F401
from io import BytesIO
import unittest
from unittest.mock import patch, MagicMock

from app.services import batch_report_service as reports
from app.services import fixed_batch_authoring as authority
from app.services import skill_result_view_service as views


class BatchReportOwnershipTests(unittest.TestCase):
    def test_frozen_row_grouping_is_checked_before_material_or_model_access(self):
        from app.services import user_table_review as table
        from app.services.general_workflow_v2_executors import NodeFailure
        ctx = MagicMock(parent_run_id='r')
        with patch.object(table, 'fetch_one', return_value={'skill_version_snapshot_json':{'batch_grouping':'row'}}), patch.object(table, 'read_material') as material:
            with self.assertRaises(NodeFailure) as caught:
                table.prepare(ctx, {'mapping':{'group_key_field':'编号'}})
            self.assertEqual(caught.exception.code, 'batch_flow_grouping_mismatch')
            material.assert_not_called()
        authority.validate_table_grouping('row',{'group_key_field':None})
        authority.validate_table_grouping('group',{'group_key_field':'编号'})
        with self.assertRaisesRegex(ValueError,'batch_flow_grouping_mismatch'):
            authority.validate_table_grouping('group',{'group_key_field':None})

    def test_report_proof_expires_on_edits_count_changes_continuation_and_regeneration(self):
        schema = {'author_shape': {'version':1,'kind':'row','conclusion':{'label':'结论','options':['通过']},'fields':[],'sections':[]},
                  'batch_report': {'requirement':'按科室统计'}}
        rows = [dict(label='001', display='通过')]
        report = dict(status='done', row_count=1, started_at='2026-11-06T10:01:00+00:00',
                      snapshot_hash=reports.cells_hash(reports.author_rows_xlsx(schema['author_shape'], rows)))
        row = dict(status='success', ended_at='2026-11-06T10:00:00+00:00', skill_version_snapshot_json={
            'batch_report_confirmation': reports.report_identity(report, schema)})
        with patch.object(reports, '_parent', return_value=(row,schema)), patch.object(reports, 'batch_rows', return_value=(rows,schema['author_shape'])), patch.object(reports, 'fetch_one', side_effect=lambda c,q,p: {'n':1} if 'count(*)' in q else report):
            self.assertTrue(reports.report_matches(None,'r',user_id='u',role='member'))
            rows[0]['display'] = '待人工判断'
            self.assertFalse(reports.report_matches(None,'r',user_id='u',role='member'))
            rows[0]['display'] = '通过'
            report['row_count'] = 2
            self.assertFalse(reports.report_matches(None,'r',user_id='u',role='member'))
            report['row_count'] = 1
            row['ended_at'] = '2026-11-06T10:02:00+00:00'
            self.assertFalse(reports.report_matches(None,'r',user_id='u',role='member'))
            row['ended_at'] = '2026-11-06T10:00:00+00:00'
            report['started_at'] = '2026-11-06T10:03:00+00:00'
            self.assertFalse(reports.report_matches(None,'r',user_id='u',role='member'))

    def test_frozen_parent_requirement_wins_over_shared_single(self):
        run = dict(run_id='r', user_id='u', inputs_json={'_table_review': {}},
                   skill_version_snapshot_json={'batch_report': {'requirement': '按科室统计'}})
        run['inputs_json']['_table_review'] = {'kind': 'table'}
        with patch.object(reports, 'ensure_run_read_access'), patch.object(reports, '_frozen_child_versions', return_value={'user_table_review/v1': 'c'}), patch.object(reports, 'fetch_one', side_effect=[run, {'output_schema_json': {'author_shape': {}, 'batch_report': {'requirement': '旧要求'}}}]):
            _, schema = reports._parent(None, 'r', user_id='u', role='member')
        self.assertEqual(reports.report_requirement(schema), '按科室统计')

    def test_child_version_comes_from_run_even_when_draft_changed(self):
        with patch('app.core.database.fetch_one', return_value={'skill_version_snapshot_json': {'batch_child_versions': {'judge': 'old'}}}) as read:
            self.assertEqual(views._frozen_child_versions(None, 'r')['user_table_review/v1'], 'old')
            self.assertEqual(read.call_count, 1)

    def test_docx_always_retains_host_counts_and_limitations(self):
        from docx import Document
        doc = Document(); doc.add_paragraph('模型写的报告')
        raw = BytesIO(); doc.save(raw)
        rows = [dict(label='第一份', state='not_checked', display='没查成', reasons=['材料未准备好']),
                dict(label='第二份', state='manual_required', display='待人工判断')]
        result = Document(BytesIO(reports.append_host_accounting(raw.getvalue(), rows)))
        text = '\n'.join(p.text for p in result.paragraphs)
        self.assertIn('对象共 2 个', text)
        self.assertIn('未完成 1 个', text)
        self.assertIn('需人工 1 个', text)
        self.assertIn('第一份：材料未准备好', text)

    def test_personal_member_author_and_admin_only(self):
        skill = dict(owner_user_id='u', visibility_scope='user', status='draft')
        for role, owner, scope, active, allowed in [('member','u','user',True,True), ('viewer','u','user',True,False),
            ('member','other','user',True,False), ('member','u','shared',True,False), ('member','u','user',False,False),
            ('admin','other','shared',True,True)]:
            with self.subTest(role=role, owner=owner, scope=scope, active=active):
                actor = dict(role=role, is_active=active, access_profile='full')
                with patch.object(authority, 'fetch_one', return_value=actor), patch('app.services.batch_check_service.fixed_batch_child', return_value={'skill_id':'c','skill_version_id':'v'}), patch('app.services.encounter_skill_run_launch.eligible_child', return_value={}), patch('app.services.patient_record_publish_service.assert_encounter_publish_ready'):
                    if allowed:
                        authority.assert_record_author(None, skill={**skill,'owner_user_id':owner,'visibility_scope':scope}, definition={}, user_id='u')
                    else:
                        with self.assertRaises(ValueError):
                            authority.assert_record_author(None, skill={**skill,'owner_user_id':owner,'visibility_scope':scope}, definition={}, user_id='u')

    def test_d1_keeps_single_record_fact_acceptance(self):
        with patch.object(authority, 'fetch_one', return_value=dict(role='member',is_active=True,access_profile='full')), patch('app.services.batch_check_service.fixed_batch_child', return_value={'skill_id':'c','skill_version_id':'v'}), patch('app.services.encounter_skill_run_launch.eligible_child', return_value={}), patch('app.services.patient_record_publish_service.assert_encounter_publish_ready', side_effect=ValueError('encounter_trial_fact_check_required')):
            with self.assertRaisesRegex(ValueError,'encounter_trial_fact_check_required'):
                authority.assert_record_author(None,skill=dict(owner_user_id='u',visibility_scope='user'),definition={},user_id='u')


if __name__ == '__main__':
    unittest.main()
