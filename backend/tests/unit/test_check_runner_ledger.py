"""Synthetic inputs for the generic check ledger; no model or database calls."""
from copy import deepcopy
from dataclasses import FrozenInstanceError
import unittest

from app.services.check_runner import ledger
from app.services.check_runner.model import (
    BasisItem, CODES, LABELS, MODEL_CODES, Cell, CheckItem, Group, PairRecord, Scope,
    ScopeDecision, ToolBindings, ToolSpec, Unit,
)


def u(i, g):
    return Unit(unit_id=i, group_id=g, text=i, fields={}, source={})


def submission(check_id='check_1', target_id='u1', **fields):
    return dict(check_id=check_id, target_id=target_id, conclusion_code='no_concern',
                explanation='已检查', unit_ids=[], basis_ids=[], pair_ids=[], **fields)


class LedgerTest(unittest.TestCase):
    def setUp(self):
        self.units = [u('u1', 'g1'), u('u2', 'g1'), u('u3', 'g2'),
                      u('u4', None), u('u5', 'g2')]
        self.groups = [Group('g1', '组1', ('u1', 'u2')),
                       Group('g2', '组2', ('u3', 'u5'))]
        self.scopes = [Scope('s1', '每个甲类条目', 'each'),
                       Scope('s2', '同组全部条目', 'group', requires='s1')]
        self.checks = [CheckItem('check_1', '检查一', '逐个检查', 's1'),
                       CheckItem('check_2', '检查二', '整组检查', 's2')]
        self.dec = [ScopeDecision('u1', ['s1'], '在范围内', ''),
                    ScopeDecision('u2', [], '同组其他条目', ''),
                    ScopeDecision('u3', [], '同组其他条目', ''),
                    ScopeDecision('u4', [], '无法归组', '', origin='host'),
                    ScopeDecision('u5', [], '未判断', '', status='pending')]

    def test_validate_scopes_rejects_bad_requires(self):
        cases = [
            [Scope('s1', '范围一', 'group', requires='s1')],
            [self.scopes[0], Scope('s2', '范围二', 'group', requires='s9')],
            [Scope('s1', '范围一', 'group'), Scope('s2', '范围二', 'group', requires='s1')],
            [self.scopes[0], Scope('s1', '范围二', 'each')],
            [self.scopes[0], Scope('s2', '范围二', 'each', requires='s1')],
        ]
        for scopes in cases:
            with self.subTest(scopes=scopes):
                with self.assertRaisesRegex(ValueError, '^check_runner_scope_invalid$'):
                    ledger.validate_scopes(scopes)

    def test_validate_scopes_accepts_forward_reference_and_empty(self):
        self.assertIsNone(ledger.validate_scopes(list(reversed(self.scopes))))
        self.assertIsNone(ledger.validate_scopes([]))

    def test_expected_cells_respects_requires_and_pending(self):
        self.assertEqual(ledger.expected_cells(self.checks, self.scopes, self.units,
                                               self.groups, self.dec),
                         [('check_1', 'u1'), ('check_2', 'g1')])

    def test_group_scope_without_requires_covers_all_groups(self):
        scopes = [self.scopes[0], Scope('s2', '同组全部条目', 'group')]
        self.assertEqual(ledger.expected_cells(self.checks, scopes, self.units,
                                               self.groups, self.dec),
                         [('check_1', 'u1'), ('check_2', 'g1'), ('check_2', 'g2')])

    def test_expected_cells_follows_checks_units_and_groups_order(self):
        self.dec[1].scope_ids = ['s1']
        self.dec[2].scope_ids = ['s1']
        self.dec[4].scope_ids = ['s1']  # Pending membership cannot create a cell.
        result = ledger.expected_cells(list(reversed(self.checks)), self.scopes,
                                       list(reversed(self.units)), list(reversed(self.groups)),
                                       list(reversed(self.dec)))
        self.assertEqual(result, [('check_2', 'g2'), ('check_2', 'g1'),
                                  ('check_1', 'u3'), ('check_1', 'u2'), ('check_1', 'u1')])

    def test_requires_does_not_match_pending_or_another_group(self):
        self.dec[0].scope_ids = []
        self.dec[4].scope_ids = ['s1']
        self.assertEqual(ledger.expected_cells(self.checks, self.scopes, self.units,
                                               self.groups, self.dec), [])

    def test_accept_validates_types_and_codes(self):
        expected = [('check_1', 'u1'), ('check_2', 'g1')]
        invalid = submission()
        invalid['conclusion_code'] = 'bogus'
        wrong_list = submission()
        wrong_list['unit_ids'] = 'u1'
        first = submission('check_2', 'g1')
        first.update(conclusion_code='issue', explanation='发现问题', unit_ids=['u1'])
        got, missing = ledger.accept(expected, [invalid, wrong_list, first,
                                                submission('check_2', 'g1')])
        self.assertEqual(missing, [('check_1', 'u1')])
        self.assertEqual(got[('check_2', 'g1')].code, 'issue')
        self.assertEqual(got[('check_2', 'g1')].explanation, '发现问题')

    def test_accept_rejects_bad_types_and_missing_fields_per_cell(self):
        bad_fields = {
            'check_id': [None, 1, [], {}], 'target_id': [None, 1, [], {}],
            'conclusion_code': [None, 1, [], {}], 'explanation': [None, 1, [], {}],
            'unit_ids': [None, 'u1', ('u1',), [1], [{}]],
            'basis_ids': [None, 'b1', ('b1',), [1], [{}]],
            'pair_ids': [None, 'p1', ('p1',), [1], [{}]],
        }
        expected = [('check_1', 'u1')]
        for field, values in bad_fields.items():
            for value in values:
                with self.subTest(field=field, value=value):
                    row = submission()
                    row[field] = value
                    self.assertEqual(ledger.accept(expected, [row]), ({}, expected))
            row = submission()
            del row[field]
            with self.subTest(missing=field):
                self.assertEqual(ledger.accept(expected, [row]), ({}, expected))
        self.assertEqual(ledger.accept(expected, [None, [], 'row', 1]), ({}, expected))

    def test_accept_only_expected_pairs_and_model_codes(self):
        expected = [('check_1', 'u1'), ('check_2', 'g1')]
        self.assertEqual(set(MODEL_CODES), set(CODES) - {'not_checked', 'out_of_scope'})
        for code in MODEL_CODES:
            with self.subTest(code=code):
                row = submission()
                row['conclusion_code'] = code
                got, missing = ledger.accept(expected, [submission('unknown'),
                                                        submission(target_id='unknown'), row])
                self.assertEqual(got[expected[0]].code, code)
                self.assertEqual(missing, [expected[1]])

    def test_host_only_codes_from_model_count_as_missing(self):
        # A model "placeholder" not_checked must go through the missing-cell retry, not be kept.
        expected = [('check_1', 'u1')]
        for code in ('not_checked', 'out_of_scope'):
            with self.subTest(code=code):
                row = submission()
                row['conclusion_code'] = code
                self.assertEqual(ledger.accept(expected, [row]), ({}, expected))

    def test_accept_preserves_missing_order_and_owns_reference_lists(self):
        expected = [('check_2', 'g1'), ('check_1', 'u1'), ('check_3', 'u2')]
        row = submission()
        row.update(unit_ids=['u1'], basis_ids=['b1'], pair_ids=['p1'],
                   origin='host', gap='call_failed')
        original = deepcopy(row)
        got, missing = ledger.accept(expected, [row])
        self.assertEqual(missing, [expected[0], expected[2]])
        cell = got[('check_1', 'u1')]
        self.assertEqual((cell.origin, cell.gap), ('model', None))
        self.assertEqual(row, original)
        for field in ('unit_ids', 'basis_ids', 'pair_ids'):
            row[field].append('other')
            self.assertEqual(getattr(cell, field), original[field])

    def test_finalize_preserves_accepted_and_fills_host_gaps_in_order(self):
        expected = [('check_1', 'u1'), ('check_2', 'g1')]
        accepted, _ = ledger.accept(expected, [submission('check_2', 'g1')])
        before = deepcopy(accepted)
        cells = ledger.finalize(expected, accepted)
        self.assertEqual(list(cells), expected)
        self.assertEqual(accepted, before)
        self.assertEqual(cells[expected[1]], before[expected[1]])
        self.assertEqual(cells[expected[0]], Cell('check_1', 'u1', 'not_checked',
                                                 origin='host', gap='not_submitted'))
        self.assertEqual(ledger.finalize(expected, {}, gap_for_missing='call_failed')[expected[0]].gap,
                         'call_failed')

    def test_coverage_separates_reference_pending_unassigned(self):
        cov = ledger.coverage(self.units, self.groups, self.dec)
        self.assertEqual(cov, dict(total=5, included=1, by_scope={'s1': 1}, reference=2,
                                   unassigned=['u4'], scope_pending=['u5'],
                                   reason_groups={'同组其他条目': ['u2', 'u3']}))

    def test_coverage_counts_multiple_scopes_once_and_ignores_pending_membership(self):
        self.dec[0].scope_ids = ['s1', 's3', 's1']
        self.dec[1].scope_ids = ['s3']
        self.dec[4].scope_ids = ['s1']
        cov = ledger.coverage(self.units, self.groups, list(reversed(self.dec)))
        self.assertEqual(cov['included'], 2)
        self.assertEqual(cov['by_scope'], {'s1': 1, 's3': 2})
        self.assertEqual(cov['reference'], 1)
        self.assertEqual(cov['scope_pending'], ['u5'])
        self.assertEqual(cov['reason_groups'], {'同组其他条目': ['u3']})

    def test_coverage_missing_decision_stays_pending(self):
        cov = ledger.coverage(self.units, self.groups, self.dec[:4])
        self.assertEqual(cov['scope_pending'], ['u5'])
        self.assertEqual(cov['reference'], 2)

    def test_completion_not_complete_when_pending(self):
        cov = ledger.coverage(self.units, self.groups, self.dec)
        cells = ledger.finalize([('check_1', 'u1')], {})
        self.assertEqual(ledger.completion(list(cells.values()), cov)['status'], 'not_completed')
        self.assertEqual(ledger.completion([Cell('check_1', 'u1', 'no_concern')], cov)['status'],
                         'partial')

    def test_completion_counts_codes_and_gaps(self):
        cells = [Cell('check_1', 'u1', 'no_concern'),
                 Cell('check_2', 'u1', 'manual_required', gap='source_unresolved'),
                 Cell('check_3', 'u1', 'not_checked', gap='call_failed'),
                 Cell('check_4', 'u1', 'not_checked', gap='call_failed')]
        result = ledger.completion(cells, {'scope_pending': []})
        self.assertEqual(result, dict(total=4, counts={code: sum(c.code == code for c in cells)
                                                       for code in CODES}, status='partial',
                                      gaps={'source_unresolved': 1, 'call_failed': 2},
                                      technical_incomplete=True))

    def test_completion_only_unfinished_cells_is_not_completed(self):
        for cells in ([Cell('check_1', 'u1', 'not_checked')],
                      [Cell('check_1', 'u1', 'not_checked', gap='invalid_submission')]):
            with self.subTest(cells=cells):
                result = ledger.completion(cells, {'scope_pending': []})
                self.assertEqual(result['status'], 'not_completed')
                self.assertTrue(result['technical_incomplete'])

    def test_completion_zero_cells_is_nothing_to_check_unless_pending(self):
        result = ledger.completion([], {'scope_pending': []})
        self.assertEqual((result['status'], result['technical_incomplete']), ('nothing_to_check', False))
        result = ledger.completion([], {'scope_pending': ['u5']})
        self.assertEqual((result['status'], result['technical_incomplete']), ('not_completed', True))

    def test_completion_business_downgrade_is_not_technical(self):
        result = ledger.completion([Cell('check_1', 'u1', 'manual_required', gap='basis_required'),
                                    Cell('check_2', 'u1', 'manual_required', gap='source_unresolved')],
                                   {'scope_pending': []})
        self.assertEqual((result['status'], result['technical_incomplete']), ('complete', False))

    def test_completion_valid_decisions_without_gaps_are_complete(self):
        cells = [Cell(str(i), 'u1', code) for i, code in enumerate(CODES) if code != 'not_checked']
        self.assertEqual(ledger.completion(cells, {'scope_pending': []})['status'], 'complete')

    def test_group_verdict(self):
        self.assertEqual(ledger.group_verdict([Cell('a', 't', 'no_concern'), Cell('b', 't', 'issue')]), '不合理')
        for code in ('not_checked', 'manual_required'):
            with self.subTest(code=code):
                self.assertEqual(ledger.group_verdict([Cell('a', 't', 'no_concern'), Cell('b', 't', code)]), '需人工')
        self.assertEqual(ledger.group_verdict([Cell('a', 't', 'no_concern'), Cell('b', 't', 'not_applicable')]), '合理')
        self.assertEqual(ledger.group_verdict([Cell('a', 't', 'out_of_scope')]), '合理')
        self.assertEqual(ledger.group_verdict([]), '需人工')

    def test_model_defaults_and_shared_contract(self):
        from app.services import check_items_contract
        self.assertIs(CODES, check_items_contract.CODES)
        self.assertIs(LABELS, check_items_contract.LABELS)
        self.assertEqual(CheckItem('c', '检查一', '检查条目', 's').tools, ())
        self.assertFalse(CheckItem('c', '检查一', '检查条目', 's').no_concern_requires_basis)
        self.assertEqual(Scope('s', '每个条目', 'each').requires, None)
        first, second = Cell('c', 'u1', 'issue'), Cell('c', 'u2', 'issue')
        for field in ('unit_ids', 'basis_ids', 'pair_ids'):
            getattr(first, field).append('reference')
            self.assertEqual(getattr(second, field), [])
        tool = ToolSpec('lookup', '资料查找', '查找资料', (('name', '名称', True),), {})
        bindings: ToolBindings = {'lookup': {'name': '名称'}}
        self.assertEqual(bindings[tool.name]['name'], '名称')
        pair = PairRecord('p1', 'g1', 'c', 'u1', 'u2', 'hit')
        self.assertEqual(pair.shared_ingredients, ())
        basis = BasisItem('b1', 'guideline', '资料一', None, None, '原文', 'r1', {})
        self.assertEqual(basis.text, '原文')
        with self.assertRaises(FrozenInstanceError):
            self.units[0].text = 'changed'
