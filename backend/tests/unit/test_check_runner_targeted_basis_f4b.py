"""Multi-target fairness, truncated-source recovery and supplement accounting."""
from collections import Counter
from copy import deepcopy
from functools import partial
import unittest
from unittest.mock import Mock, patch

from app.services.check_runner import basis, cells, ledger, report, run_table_object
from app.services.check_runner.model import BasisItem, CheckItem, Group, Scope, ScopeDecision, Unit
from backend.tests.unit.test_check_runner_report import object_input, sample, version
from backend.tests.unit.test_check_runner_targeted_basis import row, source


class TargetFairnessTests(unittest.TestCase):
    def setUp(self):
        self.units = [Unit(f'u{i}', 'g1', f'目标{i}', {}, {}) for i in (1, 2)]
        self.groups = [Group('g1', '对象', ('u1', 'u2'))]
        self.checks = [CheckItem(f'c{i}', f'检查{i}', f'执行{i}', 's1') for i in (1, 2, 3)]

    def collect(self, check_count):
        targets = [(c.check_id, u.unit_id) for c in self.checks[:check_count] for u in self.units]
        results = []
        for c, u in targets:
            results.extend([[source(f'{c}-{u}-{i}', '文' * 1000) for i in range(4)], []])
        return basis.collect(targets=targets, units=self.units, groups=self.groups,
            check_items=self.checks, tool_bindings={}, tool_options={}, providers={},
            kb_search=Mock(side_effect=results), max_chars=2000 * check_count)

    def test_one_check_two_targets_each_get_one_full_result(self):
        delivered, gaps = self.collect(1)
        self.assertEqual([(b.source_ref, len(b.text)) for b in delivered],
                         [('c1-u1-0', 1000), ('c1-u2-0', 1000)])
        self.assertEqual(gaps['truncated'], [])

    def test_three_checks_two_targets_balance_both_levels(self):
        delivered, gaps = self.collect(3)
        self.assertEqual(Counter(b.source_ref.rsplit('-', 1)[0] for b in delivered),
                         Counter({f'c{c}-u{u}': 1 for c in (1, 2, 3) for u in (1, 2)}))
        self.assertEqual([len(b.text) for b in delivered], [1000] * 6)
        self.assertEqual(gaps['truncated'], [])

    def test_supplement_interleaves_targets_then_balances_checks(self):
        for check_count, text_chars in ((1, 4000), (3, 2000)):
            with self.subTest(check_count=check_count):
                queries = [(c.check_id, u.unit_id, f'{c.check_id}-{u.unit_id}')
                           for c in self.checks[:check_count] for u in self.units]
                search = Mock(side_effect=[[source(f'{query}-{i}', '文' * text_chars)
                                           for i in range(3)] for _, _, query in queries])
                added = basis.supplement(queries, [], search)
                self.assertEqual(Counter(b.source_ref.rsplit('-', 1)[0] for b in added),
                                 Counter({query: 1 for _, _, query in queries}))
                self.assertEqual(sum(len(b.text) for b in added), 8000)
                self.assertEqual(search.call_count, len(queries))

    def test_full_sources_stay_deduplicated_but_truncated_source_can_return(self):
        old = [BasisItem('b1', 'guideline', **source('short', '前缀')),
               BasisItem('b2', 'guideline', **source('full', '完整'))]
        search = Mock(return_value=[source('short', '全文' * 5000), source('full'), source('short')])
        added = basis.supplement([('c1', 'u1', '需求'), ('c1', 'u2', '需求二')], old, search,
                                 truncated_ids=['b1'])
        self.assertEqual([(b.basis_id, b.source_ref, len(b.text)) for b in added], [('b3', 'short', 8000)])
        self.assertEqual(added[0].locator, old[0].locator)
        self.assertEqual(old[0].text, '前缀')


class ModuleFirstTests(unittest.TestCase):
    def test_object_bound_module_results_are_not_crowded_out_by_search_hits(self):
        unit = Unit('u1', 'g1', '目标', {'名称': '甲'}, {})
        check = CheckItem('c1', '检查', '执行', 's1', tools=('drug_label',))
        provider = Mock(return_value={'results': [source(f'label-{i}', '模' * 1000) for i in range(2)]})
        search = Mock(side_effect=[[source(f'kb-{q}-{i}', '检' * 1000) for i in range(4)] for q in (1, 2)])
        delivered, _ = basis.collect(targets=[('c1', 'u1')], units=[unit], groups=[Group('g1', '对象', ('u1',))],
            check_items=[check], tool_bindings={'drug_label': {'name': '名称'}}, tool_options={},
            providers={'drug_label': provider}, kb_search=search, max_chars=3000)
        # Module and search alternate, module first: label-0, kb-1-0, label-1 fit the budget;
        # search-first ordering would have delivered three search hits and no module result.
        self.assertEqual({b.source_ref for b in delivered}, {'label-0', 'kb-1-0', 'label-1'})


class SupplementVisibilityTests(unittest.TestCase):
    def test_failed_rejudge_counts_call_once_and_logs_no_material(self):
        for outcome, attempts in ((OSError('private exception text'), 1), (None, 2), ({'wrong': []}, 2)):
            with self.subTest(outcome=type(outcome).__name__):
                stats = {}
                model = Mock(side_effect=[{'cells': [row(), row('c2')]}, outcome, outcome])
                with self.assertLogs('app.services.check_runner.cells', level='WARNING') as logs:
                    result = cells.run_group(Group('g1', '对象', ('u1',)),
                        [Unit('u1', 'g1', '目标', {}, {})],
                        [CheckItem(c, '检查', '执行', 's1') for c in ('c1', 'c2')],
                        [Scope('s1', '范围', 'each')], [ScopeDecision('u1', ['s1'], '纳入', '纳入')],
                        [('c1', 'u1'), ('c2', 'u1')], [], [], '规则', call=model,
                        kb_search=Mock(return_value=[source(text='private material text')]), supplement_stats=stats, result_scope='all')
                self.assertEqual(stats, dict(triggered_cells=2, added_basis=1, changed_cells=0,
                                             rejudge_failed_calls=1, ref_followed=0, ref_added=0))
                self.assertTrue(all(c.code == 'manual_required' and c.origin == 'model' for c in result.values()))
                self.assertEqual(len(logs.records), attempts)
                self.assertTrue(all('check_runner_supplement_rejudge_failed' in line for line in logs.output))
                self.assertNotIn('private', '\n'.join(logs.output))
                self.assertEqual(model.call_count, 1 + attempts)

    def test_host_redelivers_truncated_source_and_can_rejudge_from_it(self):
        model = Mock(side_effect=[{'cells': [row()]},
                                  {'cells': [row(conclusion_code='no_concern', basis_ids=['b2'])]}])
        search = Mock(return_value=[source('same', '全文' * 1000)])
        collect = partial(basis.collect, max_chars=500)
        with patch('app.services.check_runner.basis.collect', collect), patch(
                'app.services.knowledge_source_projection_service.project_receipt_refs_with_usage', return_value={}):
            result = run_table_object(None, run_id='run1', version_meta=version(), obj=object_input(),
                user_id='actor', emit=Mock(), deps=dict(providers={}, kb_search=search, cells_call=model,
                    scope_call=Mock(return_value={'decisions': [dict(unit_id='u1', scope_ids=['s1'],
                        reason_label='纳入', reason='纳入')]})))
        value = result['output_object']
        self.assertEqual([len(b['text']) for b in value['basis']], [500, 2000])
        self.assertEqual([b['source_ref'] for b in value['basis']], ['same', 'same'])
        self.assertEqual(value['basis_gaps']['truncated'], ['b1'])
        self.assertEqual(value['cells'][0]['basis_ids'], ['b2'])
        self.assertEqual(value['completion']['supplement'], dict(triggered_cells=1, added_basis=1,
                                                                changed_cells=1, rejudge_failed_calls=0, ref_followed=0, ref_added=0))
        report.validate_report(value, binding=value['binding'])

    def test_report_changed_cells_is_exact_and_counts_only_nonmanual_supplements(self):
        original = sample()
        original['cells'][0]['origin'] = 'supplement'
        for code in ('no_concern', 'manual_required'):
            value = deepcopy(original)
            value['cells'][0].update(code=code, code_label=cells.LABELS[code])
            value['completion'] = ledger.completion([cells.Cell('c1', 'u1', code)], value['coverage'])
            value['verdict'] = ledger.group_verdict([cells.Cell('c1', 'u1', code)])
            expected = int(code != 'manual_required')
            value['completion']['supplement'] = dict(triggered_cells=1, added_basis=1,
                changed_cells=expected, rejudge_failed_calls=0, ref_followed=0, ref_added=0)
            report.validate_report(value, binding=value['binding'])
            value['completion']['supplement']['changed_cells'] = 1 - expected
            with self.assertRaisesRegex(ValueError, 'accounting_invalid'):
                report.validate_report(value, binding=value['binding'])

    def test_report_validates_rejudge_failure_count(self):
        value = sample()
        stats = dict(triggered_cells=1, added_basis=1, changed_cells=0, rejudge_failed_calls=1, ref_followed=0, ref_added=0)
        value['completion']['supplement'] = stats
        report.validate_report(value, binding=value['binding'])
        for invalid in (-1, True, 2, '1'):
            stats['rejudge_failed_calls'] = invalid
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, 'accounting_invalid'):
                report.validate_report(value, binding=value['binding'])
        stats.update(rejudge_failed_calls=1, added_basis=0)
        with self.assertRaisesRegex(ValueError, 'accounting_invalid'):
            report.validate_report(value, binding=value['binding'])
