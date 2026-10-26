import os
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from app.core import database, execution_settings
from app.core.database import dumps_json
from app.services import user_table_review as table


def supply(status='gap', days=None, reason='missing_input'):
    return {'version': 'supply-days/v2', 'status': status, 'days': days, 'reason': reason,
            'formula': 'specification * quantity / (single_dose * doses_per_day)',
            'input_refs': ['ref-%d' % i for i in range(4)], 'normalized': {},
            'terminology_ref': 'seed', 'terminology': {'frequency': {'x': 'y' * 500}, 'route': {'x': 'y' * 500}},
            'frequency_projection': {'basis': 'fixed', 'detail': 'z' * 300},
            'raw_inputs': {'specification': '20mg', 'quantity': '', 'dose': '20mg', 'frequency': 'qd'},
            'meaning': '本处方供药天数，不代表实际服药或总疗程'}


def obj(rows, cell_refs=None):
    return dict(item_key='k', group_key='g', row_indices=[r['row'] for r in rows], rows=rows,
                cell_refs=cell_refs or {}, gaps=[])


class PoolFloor(TestCase):
    def test_floor_covers_every_worker_batch_at_full_concurrency(self):
        with patch.dict(os.environ, {'BATCH_CONCURRENCY': '6'}):
            self.assertEqual(execution_settings.run_pool_floor(), 4 * (6 + 1) + 10)
        with patch.dict(os.environ, {'BATCH_CONCURRENCY': '8'}):
            self.assertEqual(execution_settings.run_pool_floor(), 4 * (8 + 1) + 10)

    def test_pool_uses_the_larger_of_configured_and_floor(self):
        created = []
        settings = SimpleNamespace(pg_dsn='postgresql://synthetic', pg_pool_min_size=2, pg_pool_max_size=10)
        for configured, expected in ((10, 38), (60, 60)):
            settings.pg_pool_max_size = configured
            with patch.object(database, '_pool', None), patch.object(database, 'get_settings', return_value=settings), \
                    patch.object(database, 'ConnectionPool', side_effect=lambda **kw: created.append(kw) or object()), \
                    patch.dict(os.environ, {'BATCH_CONCURRENCY': '6'}):
                database.init_pool()
            self.assertEqual(created[-1]['max_size'], expected)

    def test_run_executor_and_pool_share_the_worker_count(self):
        from app.services import general_task_service as tasks
        self.assertEqual(tasks._EXECUTOR._max_workers, execution_settings.GENERAL_TASK_WORKERS)


class ModelText(TestCase):
    def test_calculation_keeps_outcome_and_drops_audit_detail(self):
        text = table.render_object(obj([{'row': 2, 'fields': {'药品': 'A'},
                                         'calculations': {'supply_days': supply(), 'daily_dose_mg': None}}]))
        self.assertIn('"status": "gap"', text)
        self.assertIn('"reason": "missing_input"', text)
        self.assertIn('不代表实际服药或总疗程', text)
        for dropped in ('terminology', 'frequency_projection', 'raw_inputs', 'input_refs', 'supply-days/v2'):
            self.assertNotIn(dropped, text)

    def test_computed_days_and_derivation_reach_the_model(self):
        value = {**supply('computed', '14', ''), 'normalized': {'quantity': '14', 'doses_per_day': '1'}}
        text = table.render_object(obj([{'row': 2, 'fields': {'药品': 'A'},
                                         'calculations': {'supply_days': value, 'daily_dose_mg': '20'}}]))
        self.assertIn('"days": "14"', text)
        self.assertIn('"doses_per_day": "1"', text)
        self.assertIn('"daily_dose_mg": "20"', text)

    def test_limit_measures_model_text_not_stored_cell_provenance(self):
        rows = [{'row': i, 'fields': {'药品': 'A', '诊断': '病情'}} for i in range(10)]
        refs = {'ref-%d' % i: {'file_id': 'f' * 36, 'file_hash': 'h' * 64, 'sheet': 'Sheet1',
                               'coordinate': 'A%d' % i, 'raw_text': 'x' * 300} for i in range(200)}
        stored = obj(rows, refs)
        self.assertGreater(len(dumps_json(stored)), table.MAX_OBJECT_TEXT_CHARS)
        self.assertFalse(table.object_text_too_large(stored))
        long_rows = [{'row': i, 'fields': {'说明': 'x' * 7000}} for i in range(10)]
        self.assertTrue(table.object_text_too_large(obj(long_rows)))


class InterruptedSummary(TestCase):
    def items(self):
        base = dict(parent_run_id='p', iteration_node_id='review', profile=table.PROFILE, result_json=None,
                    safe_reason=None, error_code=None, attempt=1)
        return [dict(base, item_index=0, item_key='a', status='failed', error_code='workflow_skill_run_failed',
                     safe_reason='调用该能力失败', frozen_input_json=dumps_json(obj([{'row': 2, 'fields': {}}]))),
                dict(base, item_index=1, item_key='b', status='running', frozen_input_json=dumps_json(obj([{'row': 3, 'fields': {}}]))),
                dict(base, item_index=2, item_key='c', status='pending', attempt=0, frozen_input_json=dumps_json(obj([{'row': 4, 'fields': {}}])))]

    def project(self, parent_status):
        from app.services import table_review_service, workflow_v2_iteration_store as store
        with patch.object(table_review_service, 'authorize', return_value=({'status': parent_status}, {})), \
                patch.object(table_review_service, 'read_access', return_value=(None, None)), \
                patch.object(store, 'items', return_value=self.items()), \
                patch('app.services.runtime_limits.table_completion', return_value={}):
            return table.summary(object(), 'p', user_id='u')

    def test_failed_run_leaves_no_object_queued_or_in_progress(self):
        p = self.project('failed')
        self.assertEqual([i['execution_status'] for i in p['items']], ['failed'] * 3)
        self.assertFalse(p['unfinished'])
        self.assertEqual(p['counts']['technical_failures'], 3)
        self.assertEqual(p['items'][0]['error_code'], 'workflow_skill_run_failed')
        self.assertEqual({i['error_code'] for i in p['items'][1:]}, {'workflow_table_run_interrupted'})
        self.assertIn('重跑未完成对象', p['items'][2]['safe_reason'])

    def test_active_run_still_shows_live_progress(self):
        p = self.project('running')
        self.assertEqual([i['execution_status'] for i in p['items']], ['failed', 'running', 'pending'])
        self.assertTrue(p['unfinished'])
