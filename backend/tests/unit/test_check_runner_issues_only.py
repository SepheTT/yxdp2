"""F17: synthetic submissions, declarations, saved reports and exports; no live services."""
from copy import deepcopy
from dataclasses import replace
from io import BytesIO
import json
import unittest
from unittest.mock import Mock, patch

from openpyxl import load_workbook
from app.services.check_runner import cells, contract, ledger, report, run_table_object
from app.services.check_runner.model import BasisItem
from backend.tests.unit import test_check_runner_cells as cell_fixtures
from backend.tests.unit.test_check_runner_cells import submission
from backend.tests.unit.test_check_runner_report import sample, version, object_input
from backend.tests.unit.test_check_runner_table_object import deps
from backend.tests.unit.test_check_runner_summary_export import item


class IssuesCellsTests(unittest.TestCase):
    def setUp(self):
        fixture = cell_fixtures.CheckRunnerCellsTests()
        fixture.setUp()
        self.fixture = fixture

    def run_group(self, call, **kwargs):
        return self.fixture.run_group(call, result_scope='issues', **kwargs)

    def test_findings_and_clear_cover_every_cell_without_basis_or_claim_validation(self):
        checks = [replace(c, no_concern_requires_basis=True) for c in self.fixture.checks]
        call = Mock(return_value={'findings': [], 'clear': {'u1': ['c1'], 'g1': ['c2']}})
        with patch.object(cells, '_validate_sources', side_effect=AssertionError('clear must skip source validation')):
            result = self.run_group(call, check_items=checks)
        self.assertEqual(list(result), self.fixture.expected)
        for cell in result.values():
            self.assertEqual((cell.code, cell.origin, cell.explanation, cell.gap), ('no_concern', 'model', '', None))
            self.assertEqual((cell.unit_ids, cell.basis_ids, cell.pair_ids), ([], [], []))
        call.assert_called_once()
        self.assertIs(call.call_args.args[1], cells.ISSUES_TOOL)
        prompt = call.call_args.args[0]
        self.assertNotIn('未见可疑必须引用依据编号', prompt[1]['content'])
        self.assertNotIn('必须引至少一个依据编号', prompt[0]['content'])
        self.assertIn('包括不适用', prompt[0]['content'])
        self.assertIn('不写理由', prompt[0]['content'])
        params = cells.ISSUES_TOOL['function']['parameters']
        self.assertEqual(params['required'], ['findings', 'clear'])
        # A finding must be able to state the conclusion its explanation reached; a narrower enum forced
        # explained no-concern cells into "issue" (old60, 10-16: 14 false positives).
        self.assertEqual(params['properties']['findings']['items']['properties']['conclusion_code']['enum'],
                         list(cells.MODEL_CODES))

    def test_missing_retries_only_missing_once_and_marks_still_missing(self):
        for recovered in (True, False):
            with self.subTest(recovered=recovered):
                call = Mock(side_effect=[{'findings': [], 'clear': {'u1': ['c1']}},
                    {'findings': [], 'clear': {'g1': ['c2']} if recovered else {}}])
                result = self.run_group(call)
                self.assertEqual(call.call_count, 2)
                self.assertNotIn('c1 | 检查一', call.call_args.args[0][1]['content'])
                cell = result[('c2', 'g1')]
                self.assertEqual((cell.code, cell.origin), ('no_concern', 'retry') if recovered else ('not_checked', 'host'))
                self.assertEqual(cell.gap, None if recovered else 'not_submitted')
                self.assertEqual(result[('c1', 'u1')].origin, 'model')

    def test_findings_win_over_clear_and_keep_validation(self):
        cases = [({'unit_ids': ['u1']}, '关键事实不符', None),
                 ({}, '关键事实不符', 'source_unresolved'),
                 ({'unit_ids': ['u1']}, '《合成资料》明确要求另一条件', 'basis_claim_unsupported'),
                 ({'basis_ids': ['b1']}, '《合成资料》明确要求另一条件', None),
                 ({'unit_ids': ['unknown']}, '关键事实不符', 'source_unresolved')]
        for refs, explanation, gap in cases:
            with self.subTest(refs=refs, explanation=explanation):
                call = Mock(return_value={'findings': [submission(conclusion_code='issue', explanation=explanation, **refs)],
                                         'clear': {'u1': ['c1'], 'g1': ['c2']}})
                cell = self.run_group(call)[('c1', 'u1')]
                self.assertEqual(cell.code, 'issue' if gap is None else 'manual_required')
                self.assertEqual(cell.gap, gap)
                self.assertTrue(cell.explanation.endswith(explanation))
                call.assert_called_once()

    def test_invalid_findings_cannot_be_laundered_through_clear(self):
        call = Mock(return_value={'findings': [submission(conclusion_code='issue', explanation=None)],
                                  'clear': {'u1': ['c1'], 'g1': ['c2']}})
        result = self.run_group(call)
        self.assertEqual(call.call_count, 2)
        self.assertEqual(result[('c1', 'u1')].code, 'not_checked')

    def test_explained_no_concern_findings_keep_their_own_conclusion(self):
        for code in ('no_concern', 'not_applicable'):
            with self.subTest(code=code):
                call = Mock(return_value={'findings': [submission(conclusion_code=code, explanation='合成对象未见可疑')],
                                          'clear': {'g1': ['c2']}})
                result = self.run_group(call)
                call.assert_called_once()
                self.assertEqual(result[('c1', 'u1')].code, code)
                self.assertEqual(result[('c1', 'u1')].explanation, '合成对象未见可疑')

    def test_clear_ignores_unknown_and_malformed_ids(self):
        accepted, missing = ledger.accept_issues(self.fixture.expected, {'findings': [],
            'clear': {'other': ['c1'], 'u1': ['unknown', None, [], 'c1', 'c1'], 'g1': 'c2'}})
        self.assertEqual(list(accepted), [('c1', 'u1')])
        self.assertEqual(missing, [('c2', 'g1')])

    def test_manual_need_supplements_and_rejudges_with_same_protocol(self):
        added = BasisItem('b2', 'guideline', '合成资料二', None, None, '合成补查内容', 'ref2', {})
        call = Mock(side_effect=[{'findings': [submission(conclusion_code='manual_required',
            explanation='缺少合成条目的条件资料', need='合成条目的条件')], 'clear': {'g1': ['c2']}},
            {'findings': [], 'clear': {'u1': ['c1']}}])
        stats = {}
        search = Mock()
        with patch('app.services.check_runner.basis.supplement', return_value=[added]) as supplement:
            result = self.run_group(call, kb_search=search, supplement_stats=stats)
        supplement.assert_called_once()
        self.assertEqual(supplement.call_args.args[0], [('c1', 'u1', '合成条目的条件')])
        self.assertIs(supplement.call_args.args[2], search)
        self.assertEqual(call.call_count, 2)
        self.assertTrue(all(c.args[1] is cells.ISSUES_TOOL for c in call.call_args_list))
        self.assertIn('这是补查后的重判', call.call_args.args[0][1]['content'])
        self.assertEqual((result[('c1', 'u1')].code, result[('c1', 'u1')].origin), ('no_concern', 'supplement'))
        self.assertEqual((stats['triggered_cells'], stats['added_basis'], stats['changed_cells']), (1, 1, 1))

    def test_supplement_findings_still_validate_and_failed_rejudge_preserves_manual(self):
        added = BasisItem('b2', 'guideline', '合成资料二', None, None, '正文', 'ref2', {})
        for revised in ({'findings': [submission(conclusion_code='issue')], 'clear': {}},
                        {'findings': [], 'clear': {}}, RuntimeError('synthetic failure')):
            call = Mock(side_effect=[{'findings': [submission(conclusion_code='manual_required',
                explanation='资料不足', need='合成条目的条件')], 'clear': {'g1': ['c2']}}, revised])
            with patch('app.services.check_runner.basis.supplement', return_value=[added]):
                result = self.run_group(call, kb_search=Mock())
            self.assertEqual(result[('c1', 'u1')].code, 'manual_required')

    def test_all_protocol_and_basis_requirement_remain_unchanged(self):
        checks = [replace(c, no_concern_requires_basis=True) for c in self.fixture.checks]
        call = Mock(return_value={'cells': [submission(), submission('c2', 'g1')]})
        result = self.fixture.run_group(call, result_scope='all', check_items=checks)
        self.assertTrue(all(c.gap == 'basis_required' for c in result.values()))
        self.assertIs(call.call_args.args[1], cells.TOOL)
        self.assertIn('未见可疑必须引用依据编号', call.call_args.args[0][1]['content'])

    def test_issues_prompt_rewrites_every_full_result_sentence(self):
        # ISSUES_SYSTEM is derived from SYSTEM by text replacement; a reworded SYSTEM must not leave it stale.
        self.assertIn('只列问题', cells.ISSUES_SYSTEM)
        self.assertIn('clear 只表示已查无问题', cells.ISSUES_SYSTEM)
        self.assertNotIn('每格先写 explanation', cells.ISSUES_SYSTEM)
        self.assertNotIn('未见问题也须引资料', cells.ISSUES_SYSTEM)
        self.assertIn('no_concern=', cells.ISSUES_SYSTEM)
        self.assertIn('必须与 explanation 的结论一致', cells.ISSUES_SYSTEM)


class IssuesContractReportTests(unittest.TestCase):
    def test_declaration_reads_both_storage_forms_and_defaults_issues(self):
        for storage_json in (False, True):
            for scope in (None, 'issues', 'all'):
                v = version()
                declaration = v['output_schema_json']['result_contract']
                declaration.pop('result_scope')
                if scope is not None: declaration['result_scope'] = scope
                if storage_json:
                    v['output_schema_json'] = json.dumps(v['output_schema_json'])
                    v['skill_config_json'] = json.dumps(v['skill_config_json'])
                else:
                    v['output_schema'] = v.pop('output_schema_json')
                    v['skill_config'] = v.pop('skill_config_json')
                self.assertEqual(contract.declaration(v)['result_scope'], scope or 'issues')
        invalid = version()['output_schema_json']['result_contract']
        invalid['result_scope'] = 'other'
        with self.assertRaises(ValueError): contract.validate_contract(invalid)

    def test_public_authoring_schema_preserves_scope_and_does_not_add_it_to_other_kinds(self):
        from app.schemas.general_authoring import ResultContract
        raw = version()['output_schema_json']['result_contract']
        raw.update(description='合成检查声明')
        for scope in ('issues', 'all', None):
            value = deepcopy(raw)
            if scope is None: value.pop('result_scope')
            else: value['result_scope'] = scope
            normalized = ResultContract.model_validate(value, context={'check_runner': {'version': 1}}).model_dump()
            self.assertEqual(normalized['result_scope'], scope or 'issues')
        self.assertNotIn('result_scope', ResultContract(kind='text', description='普通文字').model_dump())

    def test_default_runtime_uses_issues_and_seals_full_report(self):
        v = version(); v['output_schema_json']['result_contract'].pop('result_scope')
        v['output_schema_json']['result_contract']['checks'][0]['no_concern_requires_basis'] = True
        injected = deps(cells_call=Mock(return_value={'findings': [], 'clear': {'u1': ['c1']}}))
        result = run_table_object(None, run_id='run1', version_meta=v, obj=object_input(),
                                  user_id='author', emit=Mock(), deps=injected)
        self.assertEqual(result['status'], 'success')
        value = result['output_object']
        self.assertEqual(value['result_scope'], 'issues')
        self.assertEqual(len(value['cells']), 1)
        self.assertEqual(value['cells'][0]['explanation'], '')
        self.assertEqual(value['completion']['status'], 'complete')
        self.assertEqual(value['verdict'], '合理')
        report.validate_submission(result, version=v)
        self.assertIs(injected['cells_call'].call_args.args[1], cells.ISSUES_TOOL)

    def test_clear_empty_explanation_and_refs_pass_issues_but_all_keeps_basis_gate(self):
        value = sample(); value['result_scope'] = 'issues'
        value['cells'][0].update(explanation='', basis_ids=[])
        declared = contract.declaration(version()); declared['result_scope'] = 'issues'
        declared['checks'][0]['no_concern_requires_basis'] = True
        report.validate_report(value, binding=value['binding'])
        report.validate_declaration(value, declared)
        value['result_scope'] = 'all'; declared['result_scope'] = 'all'
        report.validate_report(value, binding=value['binding'])
        with self.assertRaisesRegex(ValueError, 'basis_required'):
            report.validate_declaration(value, declared)
        value.pop('result_scope')
        with self.assertRaisesRegex(ValueError, 'basis_required'):
            report.validate_declaration(value, declared)

    def test_report_scope_cannot_be_changed_at_submission_and_legacy_still_works(self):
        value = sample(); declared = contract.declaration(version())
        value['result_scope'] = 'issues'
        with self.assertRaisesRegex(ValueError, 'contract_invalid'): report.validate_declaration(value, declared)
        value['result_scope'] = 'unknown'
        with self.assertRaisesRegex(ValueError, 'scope_invalid'): report.validate_report(value, binding=value['binding'])
        value.pop('result_scope')
        report.validate_report(value, binding=value['binding'])
        report.validate_declaration(value, declared)
        declared['result_scope'] = 'issues'
        report.validate_declaration(value, declared)

    def test_chat_projection_summary_and_exports_hide_clear_but_keep_accounting(self):
        from app.services.table_review_export_service import workbook_bytes
        from app.services.user_table_review_export_service import render_check_runner_workbook
        value = sample(); value['result_scope'] = 'issues'
        value['checks'].extend([dict(check_id='c2', label='合成问题', scope_id='s1'),
                                dict(check_id='c3', label='合成人工', scope_id='s1')])
        value['cells'][0]['explanation'] = '不应出现在显示结果中的合成说明'
        value['cells'].extend([dict(value['cells'][0], check_id='c2', code='issue', code_label='问题提示', explanation='存在合成问题'),
                               dict(value['cells'][0], check_id='c3', code='manual_required', code_label='需人工', explanation='缺少合成条件')])
        from app.services.check_runner.model import Cell
        cs = [Cell(c['check_id'], c['target_id'], c['code']) for c in value['cells']]
        value['completion'] = ledger.completion(cs, value['coverage']); value['verdict'] = ledger.group_verdict(cs)
        report.validate_report(value, binding=value['binding'])
        text = report.chat_text(value)
        self.assertIn('其余 1 项未见问题', text)
        self.assertNotIn('未见可疑', text)
        self.assertNotIn('不应出现在', text)
        projected = report.project_for_table(value, {'verdict_map': {'合理': '合理', '不合理': '不合理', '需人工': '需人工'}})
        self.assertEqual(len(projected['findings']), 2)
        self.assertEqual(len(projected['check_runner_report']['cells']), 3)
        p = {'items': [item(0, value=value)]}
        summary = report.table_summary(p)
        self.assertEqual((summary['cells']['expected'], summary['cells']['judged'], summary['cells']['manual_required']), (3, 2, 1))
        self.assertEqual((len(summary['items']), summary['clear_count']), (2, 1))
        for data in (workbook_bytes(value), render_check_runner_workbook(p)):
            book = load_workbook(BytesIO(data))
            checklist = list(book['核查清单'].values)
            self.assertEqual(len(checklist), 3)
            saved = str([list(sheet.values) for sheet in book])
            self.assertNotIn('不应出现在', saved)
            self.assertNotIn('未见可疑', saved)
            self.assertNotIn('检查一', saved, 'a clear-only check must not leave an empty export column')
            self.assertIn('其余 1 项未见问题', saved)
        value['result_scope'] = 'all'
        self.assertEqual(len(report.visible_cells(value)), 2)  # Execution scope no longer controls display.
        value['display'] = {'shown':['issue','manual_required','not_checked','no_concern'], 'counts':['not_applicable','out_of_scope']}
        self.assertEqual(len(report.visible_cells(value)), 3)
        self.assertIn('不应出现在', report.chat_text(value))
        value.pop('result_scope')
        self.assertEqual(len(report.visible_cells(value)), 3)

    def test_unchecked_is_never_counted_as_clear(self):
        value = sample(); value['result_scope'] = 'issues'
        value['cells'][0].update(code='not_checked', code_label='未检查', gap='not_submitted', gap_label='未提交')
        value['completion']['technical_incomplete'] = True
        summary = report.table_summary({'items': [item(0, 'failed', value=value)]})
        self.assertEqual(summary['clear_count'], 0)
        self.assertEqual(summary['cells']['not_checked'], 1)
        self.assertEqual(summary['status'], 'partial')
        self.assertEqual([c['status'] for c in summary['items']], ['not_checked'])
        self.assertEqual([c['code'] for c in report.visible_cells(value)], ['not_checked'])
        self.assertIn('部分检查未完成', report.chat_text(value))
        self.assertNotIn('项未见问题', report.chat_text(value))

    def test_counted_only_cells_follow_the_display_policy_not_the_execution_scope(self):
        from app.services.check_runner.model import Cell
        from app.services.user_table_review_export_service import render_check_runner_workbook
        value = sample(); value.pop('result_scope', None)
        value['checks'].append(dict(check_id='c2', label='合成问题', scope_id='s1'))
        value['cells'][0]['explanation'] = '合成通过说明'
        value['cells'].append(dict(value['cells'][0], check_id='c2', code='issue', code_label='问题提示', explanation='存在合成问题'))
        cs = [Cell(c['check_id'], c['target_id'], c['code']) for c in value['cells']]
        value['completion'] = ledger.completion(cs, value['coverage']); value['verdict'] = ledger.group_verdict(cs)
        report.validate_report(value, binding=value['binding'])
        for scope in (None, 'all'):
            value['result_scope'] = scope
            p = {'items': [item(0, value=value)]}
            self.assertEqual(report.table_summary(p)['clear_count'], 1)
            self.assertIn('其余 1 项未见问题', report.chat_text(value))
            saved = str([list(s.values) for s in load_workbook(BytesIO(render_check_runner_workbook(p)))])
            self.assertIn('其余 1 项未见问题', saved)
            self.assertIn('存在合成问题', saved)
            self.assertNotIn('合成通过说明', saved)
        value['display'] = {'shown': ['issue', 'manual_required', 'not_checked', 'no_concern'],
                            'counts': ['not_applicable', 'out_of_scope']}
        p = {'items': [item(0, value=value)]}
        self.assertEqual(report.table_summary(p)['clear_count'], 0)
        self.assertNotIn('项未见问题', report.chat_text(value))
        saved = str([list(s.values) for s in load_workbook(BytesIO(render_check_runner_workbook(p)))])
        self.assertNotIn('其余', saved)
        self.assertIn('合成通过说明', saved)


def output_samples():
    """Same fictional 8 checks x 2 targets, one issue; compact serialization both ways."""
    rows = [submission(f'c{i}', f'u{j}', conclusion_code='issue' if (i,j)==(1,1) else 'no_concern',
        explanation='合成对象的数量超出能力规定范围' if (i,j)==(1,1) else '已核对合成对象的条件，未发现需要提示的问题',
        unit_ids=[f'u{j}']) for j in (1,2) for i in range(1,9)]
    return ({'cells': rows}, {'findings': rows[:1], 'clear': {'u1': [f'c{i}' for i in range(2,9)],
                                                          'u2': [f'c{i}' for i in range(1,9)]}})


if __name__ == '__main__':
    unittest.main()
