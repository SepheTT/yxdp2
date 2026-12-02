from tests.support import test_env  # noqa: F401
from io import BytesIO
import unittest
from unittest.mock import patch, MagicMock

from app.services import batch_report_service as reports
from app.services import fixed_batch_authoring as authority
from app.services import skill_result_view_service as views


def projected_word(rows):
    from app.schemas.report_blueprint import default_blueprint
    from app.services import report_blueprint_batch as blueprint
    from app.services.report_blueprint_word import render_word
    from tests.unit.test_batch_report_service import word_text
    from docx import Document

    rows = [dict(row, item_index=i) for i, row in enumerate(rows)]
    with patch.object(blueprint, '_verify_manifest', return_value=([{} for _ in rows], [])), \
         patch.object(views, 'batch_rows', return_value=(rows, {})):
        snapshot = blueprint._other_snapshot(None, {'run_id': 'r'}, 'encounter_batch_v1', {}, {}, {},
                                              user_id='u', role='member', lock_children=False)
    return word_text(Document(BytesIO(render_word(blueprint.render(default_blueprint(), snapshot)))))


class BatchReportOwnershipTests(unittest.TestCase):
    def test_cancelled_object_uses_plain_language_on_page_and_in_export(self):
        from openpyxl import load_workbook
        item = dict(item_index=0, profile='encounter_batch_v1', status='failed', safe_reason='user_stop')
        child = dict(status='cancelled', error_text='user_stop')
        row = views.project_batch_row(views._row(item, child, [], label='第一份', parent_status='cancelled'))
        self.assertEqual(row['bucket'], 'not_finished')
        self.assertEqual(row['summary'], '未完成：你已停止这份检查，尚未完成')
        shape = dict(version=1, kind='row', conclusion=dict(label='结论', options=['通过']), fields=[], sections=[])
        values = list(load_workbook(BytesIO(views.author_rows_xlsx(shape, [row]))).active.values)
        self.assertNotIn('user_stop', str(values))
        self.assertIn('你已停止这份检查，尚未完成', str(values))
        self.assertEqual(item['safe_reason'], 'user_stop', 'presentation must preserve saved diagnostics')

    def test_report_details_keep_page_buckets_separate_from_review_limitations(self):
        from copy import deepcopy
        from openpyxl import load_workbook
        message = '一致性复核只查看了部分引用，尚未核对完整依据；请人工核对完整原文。'
        shape = dict(version=1, kind='row', conclusion=dict(label='结论', options=['发现问题', '通过']), fields=[], sections=[])
        completion = dict(state='complete', label='已完成', coverage_known=True, expected=1, checked=1,
            manual_count=0, issue_count=1, pending=[], manual=[], stop_reasons=[], can_claim_clear=False,
            runtime_limits=dict(message=message, hits=[dict(code='result_projection_cap', effect='unknown')]))
        view = dict(state='done', kind='row', fields=[], sections=[], conclusion=dict(value='发现问题', display='发现问题'),
                    result_completion=completion)
        problem = dict(label='有问题且仍需复核', state='done', display='发现问题', view=view, result_completion=completion)
        manual = deepcopy(problem)
        manual.update(label='无已知问题但仍需复核', display='通过')
        manual['result_completion']['issue_count'] = 0
        unfinished = dict(label='未完成', state='not_checked', display='没查成', reasons=['材料未准备好'])
        clear = dict(label='完整通过', state='done', display='通过')
        rows = [problem, manual, unfinished, clear]
        book = load_workbook(BytesIO(views.author_rows_xlsx(shape, rows)))
        values = list(book.active.values)
        self.assertIn('结果分类', values[0], 'report must receive the same exclusive buckets as the page')
        column = values[0].index('结果分类')
        self.assertEqual([r[column] for r in values[1:]], ['有问题', '需人工核对', '未完成', '未见问题'])
        text = ' '.join(str(c) for c in values[1])
        self.assertIn('这份结果还有引用需要对照原文核对。', text)
        self.assertNotIn(message, text)
        # Limits describe what still needs review; they do not erase an already found problem.
        self.assertEqual([views.BUCKET_LABELS[views.row_bucket(r)] for r in rows], [r[column] for r in values[1:]])

    def test_report_does_not_infer_exclusive_counts_from_limit_text(self):
        text = projected_word([
            dict(state='done', display='通过', reasons=['说明中提到有 9 份未完成']),
            dict(state='not_checked', display='未完成'),
        ])
        self.assertIn('未完成 1 份，未见问题 1 份', text)
        self.assertNotIn(' 0 份', text)
        self.assertIn('说明中提到有 9 份未完成', text)

    def test_downloads_retain_partial_reference_review_even_when_checks_completed(self):
        from openpyxl import load_workbook
        message = '一致性复核只查看了部分引用，尚未核对完整依据；请人工核对完整原文。'
        shape = dict(version=1,kind='row',conclusion=dict(label='结论',options=['通过']),fields=[],sections=[])
        completion = dict(state='complete',label='已完成',coverage_known=True,expected=1,checked=1,
            manual_count=0,issue_count=0,pending=[],manual=[],stop_reasons=[],can_claim_clear=True,
            runtime_limits=dict(message=message,hits=[{'code':'result_projection_cap','effect':'unknown'}]))
        view = dict(state='done',kind='row',fields=[],sections=[],conclusion=dict(value='通过',display='通过'),
                    result_completion=completion)
        rows = [dict(label='第一份',state='done',display='通过',view=view,result_completion=completion)]
        sheet = load_workbook(BytesIO(views.author_rows_xlsx(shape,rows))).active
        public = '这份结果还有引用需要对照原文核对。'
        text = ' '.join(str(c) for r in sheet.values for c in r)
        self.assertIn(public, text)
        self.assertNotIn(message, text)
        text = projected_word(rows)
        self.assertIn(public, text)
        self.assertNotIn(message, text)
        self.assertEqual(views.row_bucket(rows[0]),'manual','unverified coverage must not count as clear')
        completion['runtime_limits'] = dict(message='曾省略的内容已在本次运行内补齐。',hits=[{'effect':'continued'}])
        self.assertEqual(views.row_bucket(rows[0]),'clear','recovered delivery does not leave a coverage gap')

    def test_word_retains_an_unfinished_objects_reading_scope(self):
        text = projected_word([dict(state='not_checked', display='未完成', reasons=['材料仅核对了可读取的部分'])])
        self.assertIn('未完成 1 份', text)
        self.assertIn('材料仅核对了可读取的部分', text)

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
        from types import SimpleNamespace

        report = dict(status='done', row_count=1, started_at='2026-11-06T10:01:00+00:00', snapshot_hash='first',
                      docx_path='exports/batch-blueprint-report.docx', xlsx_path='exports/batch-blueprint-report.xlsx')
        row = dict(status='success', ended_at='2026-11-06T10:00:00+00:00', skill_version_snapshot_json={
            'batch_report_confirmation': reports.report_identity(report)})
        def matches():
            return reports.report_matches(None, 'r', user_id='u', role='member')
        with patch.object(reports, '_parent', return_value=(row, {}, 'user_table_review/v1')), \
             patch.object(reports, 'fetch_one', return_value=report), \
             patch.object(reports, '_blueprint_snapshot', return_value=(None, SimpleNamespace(members=[{}]), 'first')) as current:
            self.assertTrue(matches())
            current.return_value = (None, SimpleNamespace(members=[{}]), 'changed')
            self.assertFalse(matches())
            current.return_value = (None, SimpleNamespace(members=[{}]), 'first')
            report['row_count'] = 2
            self.assertFalse(matches())
            report['row_count'] = 1
            row['ended_at'] = '2026-11-06T10:02:00+00:00'
            self.assertFalse(matches())
            row['ended_at'] = '2026-11-06T10:00:00+00:00'
            report['started_at'] = '2026-11-06T10:03:00+00:00'
            self.assertFalse(matches())

    def test_frozen_parent_blueprint_wins_over_shared_single(self):
        from app.schemas.report_blueprint import default_blueprint

        blueprint = default_blueprint().model_dump(mode='json')
        run = dict(run_id='r', user_id='u', skill_version_id='batch-v', inputs_json={'_table_review': {'kind': 'table'}},
                   skill_version_snapshot_json={'output_schema': {'report_blueprint': blueprint}})
        child_schema = {'result_contract': {}, 'batch_report': {'requirement': '旧要求'}}
        with patch.object(reports, 'ensure_run_read_access'), \
             patch.object(reports, '_frozen_child_versions', return_value={'user_table_review/v1': 'c'}), \
             patch.object(reports, 'fetch_one', side_effect=[run, {'output_schema_json': child_schema}]):
            _, schema, _ = reports._parent(None, 'r', user_id='u', role='member')
        self.assertEqual(schema['report_blueprint'], blueprint)
        self.assertEqual(schema['_blueprint_template_version'], 'batch-v')

    def test_child_version_comes_from_run_even_when_draft_changed(self):
        with patch('app.core.database.fetch_one', return_value={'skill_version_snapshot_json': {'batch_child_versions': {'judge': 'old'}}}) as read:
            self.assertEqual(views._frozen_child_versions(None, 'r')['user_table_review/v1'], 'old')
            self.assertEqual(read.call_count, 1)

    def test_docx_always_retains_host_counts_and_limitations(self):
        text = projected_word([
            dict(state='not_checked', display='没查成', reasons=['材料未准备好']),
            dict(state='manual_required', display='待人工判断'),
        ])
        self.assertIn('共 2 份', text)
        self.assertIn('未完成 1 份', text)
        self.assertIn('需人工核对 1 份', text)
        self.assertIn('第 1 份\n未完成\n材料未准备好', text)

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
