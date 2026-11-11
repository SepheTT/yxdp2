"""History identity and deterministic batch presentation; no business judgement changes."""
import io
import json
import unittest
from unittest.mock import patch
from openpyxl import load_workbook
from app.services import skill_result_view_service as views
from app.services.decision_result_presentation import picked


class ResultPageTests(unittest.TestCase):
    def test_only_successful_single_old_results_are_legacy(self):
        for status in ('pending', 'queued', 'running', 'failed', 'cancelled', 'blocked'):
            self.assertIsNone(views.result_view_source(dict(status=status)))
        for extra in ({'inputs': {'_batch_check': {'kind': 'batch'}}},
                      {'inputs_json': json.dumps({'_table_review': {'kind': 'user_table_review/v1'}})},
                      {'output_object': {'decision': {'completed': True}}},
                      {'skill_version_snapshot_json': json.dumps({'output_schema': {'decision_rules': {}}})}):
            self.assertIsNone(views.result_view_source(dict(status='success', **extra)))
        old = dict(status='success', skill_id='s')
        # Unshaped results are history only once the skill has a published shaped version.
        with patch.object(views, 'fetch_one', return_value={'?column?': 1}):
            self.assertEqual(views.result_view_source(old, conn=object()), 'legacy')
            self.assertIsNone(views.result_view_source(old))  # no connection: never guessed as history
            for workflow in ({'skill_version_snapshot_json': json.dumps({'workflow_definition': {'steps': []}})},
                             {'workflow_trace_json': '{"steps": []}'}):
                self.assertIsNone(views.result_view_source({**old, **workflow}, conn=object()))
        with patch.object(views, 'fetch_one', return_value=None):
            self.assertIsNone(views.result_view_source(old, conn=object()))  # still published without a shape
        self.assertEqual(views.result_view_source(dict(status='success', author_result_json=json.dumps(
            {'shape': {'kind': 'row'}, 'organized': False}))), 'author')

    def test_result_view_discriminator_and_serialized_detail_marker(self):
        run = dict(run_id='r', skill_id='s', skill_version_id='v', user_id='u',
            created_at=None, ended_at=None, status='success')
        for extra, source in [({}, 'legacy'), ({'status': 'running'}, None),
                ({'status': 'failed'}, None), ({'inputs_json': '{"_batch_check":{"kind":"batch"}}'}, None),
                ({'output_object_json': '{"decision":{"completed":true}}'}, None)]:
            with patch('app.services.object_access_policy.check_object_read_access', return_value=None), \
                 patch.object(views, 'fetch_one', return_value={**run, **extra}), \
                 patch.object(views, 'run_edits', return_value=[]):
                self.assertEqual(views.run_view(object(), 'r', user_id='u', role='reviewer')['source'], source)
        from app.schemas.skill_runs import SkillRunDetailResponse
        self.assertEqual(SkillRunDetailResponse(run_id='r', runner_scope='general', status='success',
            result_view_source='legacy').model_dump()['result_view_source'], 'legacy')

    def row(self, **kw):
        return dict(label='合成病历', display='有问题', state='done', view=None,
            result_completion=dict(state='complete', label='已完成', pending=[], manual=[], issue_count=1, manual_count=0), **kw)

    def test_bucket_priority_and_coverage_unknown(self):
        row = self.row()
        row['result_completion']['manual_count'] = 2
        self.assertEqual(views.row_bucket(row), 'problem')
        row['result_completion']['state'] = 'incomplete'
        self.assertEqual(views.row_bucket(row), 'not_finished')
        row['result_completion'].update(state='complete', issue_count=0)
        self.assertEqual(views.row_bucket(row), 'manual')
        row['result_completion']['manual_count'] = 0
        self.assertEqual(views.row_bucket(row), 'clear')
        row['result_completion']['state'] = 'coverage_unknown'
        self.assertEqual(views.row_bucket(row), 'manual')
        row['state'] = 'legacy'; row['display'] = views.NOT_CHECKED
        self.assertEqual(views.row_bucket(row), 'not_finished')
        row['view'] = {'organized': False}
        self.assertEqual(views.row_bucket(row), 'not_finished')
        row.update(state='legacy', display=views.PENDING, view=None, result_completion={})
        self.assertEqual(views.row_bucket(row), 'manual')
        row.update(state='manual_required', decision={'checks': {'a': {'hit_count': 2, 'unknown_count': 1}}})
        self.assertEqual(views.row_bucket(row), 'problem')

    def test_summary_uses_first_populated_problem_field_and_first_sentence_with_limit(self):
        row = self.row()
        row['view'] = dict(fields=[dict(label='检查说明', value='不选这一格'),
            dict(label='问题', value=''), dict(label='存在问题', value='剂量超过要求；下一句不显示。'),
            dict(label='其他问题', value='不选这一格')])
        # The conclusion has its own column, so the summary is only the main problem sentence.
        self.assertEqual(views.project_batch_row(row)['summary'], '剂量超过要求')
        row['view']['fields'][2]['value'] = '甲' * 100
        self.assertEqual(len(views.project_batch_row(row)['summary']), 60)
        row['result_completion']['issue_count'] = 0
        row['display'] = '没问题'
        self.assertEqual(views.project_batch_row(row)['summary'], '')
        row['state'] = 'not_checked'; row['reasons'] = ['模型调用失败。第二句']
        self.assertEqual(views.project_batch_row(row)['summary'], '未完成：模型调用失败')
        row['state'] = 'running'; row['display'] = '运行中'; row['reasons'] = []
        projected = views.project_batch_row(row)
        self.assertEqual(projected['display'], '运行中')
        self.assertEqual(projected['summary'], '')

    def test_counts_filter_and_export_pick_the_same_exclusive_rows(self):
        rows = []
        for state, issues, manual in [('done', 1, 2), ('done', 0, 1), ('running', 2, 3), ('done', 0, 0)]:
            r = self.row(); r['state'] = state
            r['result_completion'].update(issue_count=issues, manual_count=manual)
            rows.append(views.project_batch_row(r))
        with patch.object(views, 'batch_rows', return_value=(rows, None)):
            for bucket in views.BUCKET_LABELS:
                data = views.batch_view(None, 'batch', user_id='u', role='reviewer', display=bucket)
                self.assertEqual(data['counts'], dict(problem=1, manual=1, running=1, not_finished=0, clear=1))
                self.assertEqual(data['filtered'], data['counts'][bucket])
                self.assertEqual(data['rows'], picked(rows, bucket))
                collision = dict(rows[0], bucket='clear', display=bucket)
                if bucket != 'clear':
                    self.assertEqual(picked([collision], bucket), [])
                shape = dict(kind='row', conclusion=None, fields=[dict(key='p',label='问题',type='text')], sections=[])
                book = load_workbook(io.BytesIO(views.author_rows_xlsx(shape, picked(rows, bucket))))
                self.assertEqual(book.active.max_row - 1, data['counts'][bucket])


class SummaryWordingTests(unittest.TestCase):
    def test_list_numbers_and_source_ids_are_dropped_and_manual_rows_say_why(self):
        row = dict(label='x', display='有问题', state='done', bucket=None,
                   view=dict(fields=[dict(label='存在问题', value='1. 静脉PPI未及时改口服（R3），同日已能口服。')]),
                   result_completion=dict(state='complete', issue_count=1, manual_count=0))
        self.assertEqual(views.project_batch_row(row)['summary'], '静脉PPI未及时改口服，同日已能口服')
        row['view']['fields'][0]['value'] = '同日已能口服（氨氯地平片 po qd，R4），补充维生素B1'
        self.assertEqual(views.project_batch_row(row)['summary'], '同日已能口服（氨氯地平片 po qd），补充维生素B1')
        manual = dict(label='y', display='待人工判断', state='manual_required', bucket=None,
                      view=dict(fields=[], reasons=['查出的问题都需人工确认，结论待人工判断']),
                      result_completion=dict(state='complete', issue_count=0, manual_count=1))
        self.assertEqual(views.project_batch_row(manual)['summary'], '查出的问题都需人工确认，结论待人工判断')
