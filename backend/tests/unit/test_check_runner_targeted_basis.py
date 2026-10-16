"""Generic synthetic retrieval and one-round supplementation, without live services."""
from dataclasses import replace
import unittest
from unittest.mock import Mock, call, patch

from app.llm.client import LLMCallCancelled
from app.services.check_runner import basis, cells, report
from app.services.check_runner.model import BasisItem, CheckItem, Group, Scope, ScopeDecision, ToolSpec, Unit
from app.services.check_runner.tools import REGISTRY


def source(ref='new', text='补充原文'):
    return dict(title='来源标题', section='章节', page_no=1, text=text,
                source_ref=ref, locator={'provider': 'fixture', 'chunk_id': ref})


def row(check_id='c1', **extra):
    return dict(dict(check_id=check_id, target_id='u1', conclusion_code='manual_required',
                     explanation='已按原文核对', need='所需章节', unit_ids=[], basis_ids=[], pair_ids=[]), **extra)


class TargetedBasisTests(unittest.TestCase):
    def setUp(self):
        self.units = [Unit('u1', 'g1', '原始内容' * 100, {'标识列': '名称甲', '另一列': '名称乙'}, {}),
                      Unit('u2', 'g1', '另一原文', {'标识列': '名称甲', '另一列': 0}, {})]
        self.groups = [Group('g1', '对象一', ('u1', 'u2'))]
        self.checks = [CheckItem('c1', '检查一', '执行说明' * 100, 's1', ('module_a', 'module_b'))]
        self.bindings = {'module_a': {'name': '标识列'}, 'module_b': {'name': '另一列'}}
        for name in self.bindings:
            self.enterContext(patch.dict(REGISTRY, {name: ToolSpec(name, '模块', '取资料',
                (('name', '识别名称', True),), {})}))

    def collect(self, search, **extra):
        args = dict(targets=[('c1', 'u1')], units=self.units, groups=self.groups,
                    check_items=self.checks, tool_bindings=self.bindings,
                    tool_options={}, providers={}, kb_search=search)
        return basis.collect(**{**args, **extra})

    def test_declared_name_bindings_supply_both_queries_without_raw_text(self):
        search = Mock(return_value=[])
        self.collect(search)
        self.assertEqual(search.call_args_list, [call('检查一 名称甲 名称乙', 4),
            call(self.checks[0].instruction[:160] + ' 名称甲 名称乙', 4)])

    def test_group_names_are_deduplicated_and_preserve_zero(self):
        self.assertEqual(basis.identification_name('g1', self.units, self.groups, self.checks,
                                                  self.bindings), '名称甲 名称乙 0')

    def test_only_enabled_modules_and_declared_name_inputs_supply_names(self):
        spec = replace(REGISTRY['module_a'], inputs=(('other', '字段', True),))
        with patch.dict(REGISTRY, module_a=spec):
            checks = [replace(self.checks[0], tools=('module_a',))]
            search = Mock(return_value=[])
            self.collect(search, check_items=checks)
        self.assertEqual(search.call_args_list[0], call('检查一 ' + self.units[0].text[:80], 4))

    def test_missing_empty_or_unbound_names_use_raw_prefix(self):
        for bindings in ({}, {'module_a': {'name': '不存在'}}, {'module_a': {'name': '空列'}}):
            search = Mock(return_value=[])
            self.collect(search, tool_bindings=bindings)
            self.assertEqual(search.call_args_list[0], call('检查一 ' + self.units[0].text[:80], 4))

    def test_two_queries_merge_by_source_ref(self):
        search = Mock(side_effect=[[source('a'), source('b')], [source('a'), source('c')]])
        delivered, _ = self.collect(search)
        self.assertEqual([(b.basis_id, b.source_ref) for b in delivered],
                         [('b1', 'a'), ('b2', 'b'), ('b3', 'c')])

    def test_default_twenty_thousand_budget_balances_checks(self):
        checks = self.checks + [replace(self.checks[0], check_id='c2')]
        search = Mock(side_effect=[[source('a', '甲' * 25000)], [], [source('b', '乙' * 25000)], []])
        delivered, gaps = self.collect(search, check_items=checks, targets=[('c1', 'u1'), ('c2', 'u1')])
        self.assertEqual([len(b.text) for b in delivered], [10000, 10000])
        self.assertEqual(gaps['truncated'], ['b1', 'b2'])

    def test_supplement_deduplicates_and_uses_separate_eight_thousand_budget(self):
        old = [BasisItem('b7', 'guideline', **source('old', '原' * 20000))]
        search = Mock(return_value=[source('old'), source('a', '甲' * 10000),
                                   source('a'), source('b', '乙' * 10000)])
        added = basis.supplement([('c1', 'u1', '需求一'), ('c2', 'u1', '需求二')], old, search)
        self.assertEqual(search.call_args_list, [call('需求一', basis.SUPPLEMENT_TOP_K), call('需求二', basis.SUPPLEMENT_TOP_K)])
        self.assertEqual([(b.basis_id, b.source_ref) for b in added], [('b8', 'a'), ('b9', 'b')])
        self.assertEqual(sum(len(b.text) for b in added), 8000)
        self.assertEqual(old[0].text, '原' * 20000)
        self.assertEqual(sum(len(b.text) for b in old + added), 28000)
        for item in added:
            self.assertEqual(item.locator['chunk_id'], item.source_ref)


class SupplementCellsTests(unittest.TestCase):
    def setUp(self):
        self.group = Group('g1', '对象一', ('u1',))
        self.units = [Unit('u1', 'g1', '原始对象内容', {'标识列': '名称甲'}, {})]
        self.checks = [CheckItem('c1', '检查一', '核对原文', 's1', ('module_a',)),
                       CheckItem('c2', '检查二', '另一原文', 's1')]
        self.scopes = [Scope('s1', '所有条目', 'each')]
        self.decisions = [ScopeDecision('u1', ['s1'], '纳入', '符合范围')]
        self.basis = [BasisItem('b1', 'guideline', **source('old', '原依据'))]
        self.stats = {}
        self.enterContext(patch.dict(REGISTRY, module_a=ToolSpec('module_a', '模块', '取资料',
            (('name', '识别名称', True),), {})))

    def run_cells(self, call_model, search, **extra):
        args = dict(group=self.group, units=self.units, check_items=self.checks, scopes=self.scopes,
                    decisions=self.decisions, expected=[('c1', 'u1'), ('c2', 'u1')],
                    basis=self.basis, pairs=[], rule_text='能力原文', call=call_model, kb_search=search,
                    tool_bindings={'module_a': {'name': '标识列'}}, supplement_stats=self.stats)
        return cells.run_group(**{**args, **extra})

    def test_only_eligible_cells_rejudged_with_old_and_new_sources_once(self):
        model = Mock(side_effect=[{'cells': [row(), row('c2', conclusion_code='no_concern')]},
            {'cells': [row(conclusion_code='no_concern', basis_ids=['b2']),
                       row('c2', conclusion_code='issue', unit_ids=['u1'])]}])
        search = Mock(return_value=[source(), source('old'), source()])
        result = self.run_cells(model, search)
        search.assert_called_once_with('所需章节 名称甲', basis.SUPPLEMENT_TOP_K)
        self.assertEqual(model.call_count, 2)
        body = model.call_args.args[0][1]['content']
        self.assertIn('补查后的重判', body)
        self.assertIn('b1 | 来源标题', body)
        self.assertIn('原依据', body)
        self.assertIn('b2 | 来源标题', body)
        self.assertIn('所需章节', body)
        self.assertNotIn('c2 | 检查二', body)
        self.assertEqual([b.source_ref for b in self.basis], ['old', 'new'])
        self.assertEqual((result['c1', 'u1'].code, result['c1', 'u1'].origin), ('no_concern', 'supplement'))
        self.assertIsNone(result['c1', 'u1'].need)
        self.assertEqual(result['c2', 'u1'].code, 'no_concern')
        self.assertEqual(self.stats, dict(triggered_cells=1, added_basis=1, changed_cells=1, rejudge_failed_calls=0, ref_followed=0, ref_added=0))

    def test_no_need_or_platform_gap_does_not_search(self):
        for fields in ({'need': ''}, {'need': '  '}, {'need': None}, {'need': 1},
                       {'basis_ids': ['unknown']}, {'conclusion_code': 'issue'},
                       {'conclusion_code': 'no_concern'}):
            with self.subTest(fields=fields):
                model = Mock(return_value={'cells': [row(**fields)]})
                search = Mock()
                self.run_cells(model, search, expected=[('c1', 'u1')])
                model.assert_called_once()
                search.assert_not_called()
                self.assertEqual(self.stats, dict(triggered_cells=0, added_basis=0, changed_cells=0, rejudge_failed_calls=0, ref_followed=0, ref_added=0))
        model = Mock(return_value={'cells': [{k: v for k, v in row().items() if k != 'need'}]})
        search = Mock()
        self.run_cells(model, search, expected=[('c1', 'u1')])
        search.assert_not_called()

    def test_first_round_missing_cell_retry_finishes_before_supplement(self):
        model = Mock(side_effect=[{'cells': [row('c2', conclusion_code='no_concern')]},
                                 {'cells': [row()]}, {'cells': [row(conclusion_code='no_concern')]}])
        search = Mock(return_value=[source()])
        result = self.run_cells(model, search)
        self.assertEqual(model.call_count, 3)
        self.assertEqual(result['c1', 'u1'].origin, 'supplement')
        search.assert_called_once()

    def test_manual_still_needing_information_cannot_start_second_round(self):
        model = Mock(return_value={'cells': [row()]})
        search = Mock(return_value=[source()])
        result = self.run_cells(model, search, expected=[('c1', 'u1')])
        self.assertEqual(model.call_count, 2)
        search.assert_called_once()
        self.assertEqual(result['c1', 'u1'].origin, 'supplement')
        self.assertEqual(self.stats['changed_cells'], 0)

    def test_search_failure_empty_or_only_existing_sources_preserves_original(self):
        for outcome in (OSError('unavailable'), [], [source('old')],
                        [dict(source(), text='')], [dict(source(), source_ref='')]):
            with self.subTest(outcome=type(outcome).__name__):
                model = Mock(return_value={'cells': [row()]})
                search = Mock(side_effect=outcome) if isinstance(outcome, Exception) else Mock(return_value=outcome)
                result = self.run_cells(model, search, expected=[('c1', 'u1')])
                self.assertEqual((result['c1', 'u1'].code, result['c1', 'u1'].origin), ('manual_required', 'model'))
                self.assertEqual(len(self.basis), 1)
                model.assert_called_once()
                self.assertEqual(self.stats, dict(triggered_cells=1, added_basis=0, changed_cells=0, rejudge_failed_calls=0, ref_followed=0, ref_added=0))

    def test_rejudge_failure_invalid_or_missing_submission_preserves_original(self):
        for outcome in (OSError('unavailable'), None, {'cells': []}, {'cells': [row(conclusion_code='invalid')]}):
            with self.subTest(outcome=type(outcome).__name__):
                self.basis = self.basis[:1]
                model = Mock(side_effect=[{'cells': [row()]}, outcome])
                result = self.run_cells(model, Mock(return_value=[source()]), expected=[('c1', 'u1')])
                self.assertEqual((result['c1', 'u1'].code, result['c1', 'u1'].origin), ('manual_required', 'model'))
                self.assertEqual(self.stats['changed_cells'], 0)
                self.assertEqual(len(self.basis), 2)

    def test_rejudged_cells_pass_all_existing_source_checks(self):
        for fields, gap in [({'basis_ids': ['unknown']}, 'source_unresolved'),
                            ({'conclusion_code': 'issue'}, 'source_unresolved'),
                            ({'explanation': '依据中明确要求核对'}, 'basis_claim_unsupported'),
                            ({}, 'basis_required')]:
            with self.subTest(gap=gap):
                self.basis = self.basis[:1]
                model = Mock(side_effect=[{'cells': [row()]}, {'cells': [row(
                    **{'conclusion_code': 'no_concern', 'need': '', **fields})]}])
                checks = [replace(self.checks[0], no_concern_requires_basis=gap == 'basis_required')]
                result = self.run_cells(model, Mock(return_value=[source()]), expected=[('c1', 'u1')], check_items=checks)
                cell = result['c1', 'u1']
                self.assertEqual((cell.code, cell.gap, cell.origin), ('manual_required', gap, 'supplement'))
                self.assertEqual(self.stats['changed_cells'], 0)

    def test_search_and_rejudge_cancellation_propagate(self):
        for search_error in (True, False):
            error = LLMCallCancelled('cancelled')
            model = Mock(side_effect=[{'cells': [row()]}, error])
            search = Mock(side_effect=error) if search_error else Mock(return_value=[source()])
            with self.subTest(search_error=search_error), self.assertRaises(LLMCallCancelled):
                self.run_cells(model, search, expected=[('c1', 'u1')])

    def test_multiple_needs_share_one_rejudge_and_stats_count_actual_code_changes(self):
        model = Mock(side_effect=[{'cells': [row(), row('c2', need='另一章节')]},
                                 {'cells': [row(conclusion_code='no_concern')]}])
        search = Mock(side_effect=[[source('a')], [source('a'), source('b')]])
        result = self.run_cells(model, search)
        self.assertEqual(model.call_count, 2)
        self.assertEqual(search.call_args_list, [call('所需章节 名称甲', basis.SUPPLEMENT_TOP_K), call('另一章节 名称甲', basis.SUPPLEMENT_TOP_K)])
        self.assertEqual(result['c2', 'u1'].origin, 'model')
        self.assertEqual(self.stats, dict(triggered_cells=2, added_basis=2, changed_cells=1, rejudge_failed_calls=0, ref_followed=0, ref_added=0))

    def test_one_failed_search_does_not_discard_another_need_result(self):
        model = Mock(side_effect=[{'cells': [row(), row('c2', need='另一章节')]},
                                 {'cells': [row('c2', conclusion_code='no_concern', basis_ids=['b2'])]}])
        search = Mock(side_effect=[OSError('unavailable'), [source()]])
        result = self.run_cells(model, search)
        self.assertEqual(search.call_count, 2)
        self.assertEqual(model.call_count, 2)
        self.assertEqual(result['c1', 'u1'].origin, 'model')
        self.assertEqual(result['c2', 'u1'].origin, 'supplement')
        self.assertEqual(self.stats, dict(triggered_cells=2, added_basis=1, changed_cells=1, rejudge_failed_calls=0, ref_followed=0, ref_added=0))

    def test_supplemented_report_round_trip_and_stats_validation(self):
        from backend.tests.unit.test_check_runner_report import sample
        value = sample()
        binding = value['binding']
        value['cells'][0]['origin'] = 'supplement'
        value['cells'][0]['need'] = '缺少章节'
        value['completion']['supplement'] = dict(triggered_cells=1, added_basis=1, changed_cells=1, rejudge_failed_calls=0, ref_followed=0, ref_added=0)
        report.validate_report(value, binding=binding)
        for bad in ({'triggered_cells': 0, 'added_basis': 1, 'changed_cells': 1, 'rejudge_failed_calls': 0},
                    {'triggered_cells': 1, 'added_basis': 0, 'changed_cells': 1, 'rejudge_failed_calls': 0},
                    {'triggered_cells': 1, 'added_basis': 1, 'changed_cells': 2, 'rejudge_failed_calls': 0}):
            value['completion']['supplement'] = bad
            with self.assertRaisesRegex(ValueError, 'accounting_invalid'):
                report.validate_report(value, binding=binding)

    def test_host_uses_frozen_object_binding_and_persists_supplement_stats(self):
        from app.services.check_runner import run_table_object
        from backend.tests.unit.test_check_runner_report import object_input, version
        v = version()
        v['output_schema_json']['result_contract']['checks'][0]['tools'] = ['module_a']
        v['skill_config_json']['tool_bindings'] = {'module_a': {'name': '旧列'}}
        obj = object_input()
        obj.update(tool_inputs={'module_a': {'name': '标识列'}},
                   rows=[dict(row=2, fields={'标识列': '名称甲', '旧列': '旧名称'})])
        model = Mock(side_effect=[{'cells': [row()]},
                                 {'cells': [row(conclusion_code='no_concern', basis_ids=['b1'])]}])
        search = Mock(side_effect=[[], [], [source()]])
        deps = dict(scope_call=Mock(return_value={'decisions': [dict(unit_id='u1', scope_ids=['s1'],
            reason_label='纳入', reason='在范围内')]}), cells_call=model, providers={}, kb_search=search)
        with patch('app.services.knowledge_source_projection_service.project_receipt_refs_with_usage',
                   return_value={}) as projection:
            result = run_table_object(None, run_id='run1', version_meta=v, obj=obj,
                                      user_id='actor', emit=Mock(), deps=deps)
        value = result['output_object']
        self.assertEqual(result['status'], 'success')
        self.assertEqual(search.call_args_list, [call('检查一 名称甲', 4),
            call('核对名称 名称甲', 4), call('所需章节 名称甲', basis.SUPPLEMENT_TOP_K)])
        self.assertEqual(value['completion']['supplement'], dict(triggered_cells=1, added_basis=1, changed_cells=1, rejudge_failed_calls=0, ref_followed=0, ref_added=0))
        self.assertEqual(value['cells'][0]['origin'], 'supplement')
        self.assertEqual(value['basis'][0]['source_ref'], 'new')
        self.assertEqual(projection.call_args.args[1], ['new'])
        report.validate_report(value, binding=value['binding'])

    def test_host_supplement_failure_keeps_manual_and_records_attempt(self):
        from app.services.check_runner import run_table_object
        from backend.tests.unit.test_check_runner_report import object_input, version
        search = Mock(side_effect=[[], [], OSError('unavailable')])
        deps = dict(scope_call=Mock(return_value={'decisions': [dict(unit_id='u1', scope_ids=['s1'],
            reason_label='纳入', reason='在范围内')]}), cells_call=Mock(return_value={'cells': [row()]}),
            providers={}, kb_search=search)
        with patch('app.services.knowledge_source_projection_service.project_receipt_refs_with_usage', return_value={}):
            result = run_table_object(None, run_id='run1', version_meta=version(), obj=object_input(),
                                      user_id='actor', emit=Mock(), deps=deps)
        self.assertEqual(result['status'], 'success')
        self.assertEqual(result['output_object']['cells'][0]['code'], 'manual_required')
        self.assertEqual(result['output_object']['completion']['supplement'],
                         dict(triggered_cells=1, added_basis=0, changed_cells=0, rejudge_failed_calls=0, ref_followed=0, ref_added=0))
        self.assertIn('check_runner_kb_search_error', result['warnings'])
        deps['cells_call'].assert_called_once()
