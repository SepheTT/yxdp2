"""Reference libraries only enhance: an unusable library or an uncited found interaction
qualifies a dependent no-concern item; uncovered drugs and uncalled tools keep it."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import unittest

from tests.unit import test_check_items_contract as fixture
from app.services.check_items_contract import (declaration, validate_saved, authorize_saved_sources,
    CORRECTABLE_ITEM_GAPS, table_declaration)
from app.services.evidence_floor_service import qualify_item


class ReferenceToolItems(unittest.TestCase):
    make = fixture.CheckItemsTests.make
    window = fixture.CheckItemsTests.window
    claim = fixture.CheckItemsTests.claim
    row = fixture.CheckItemsTests.row
    append = fixture.CheckItemsTests.append
    finish = fixture.CheckItemsTests.finish

    def setUp(self):
        fixture.CheckItemsTests.setUp(self)
        check = self.version['output_schema']['result_contract']['checks'][0]
        check['no_concern_requires_tools'] = ['check_drug_interactions']
        self.frozen_version = deepcopy(self.version)
        self.acc = self.make()

    def failed_pair(self, status='db_unavailable', reasons=('ddi_package_not_installed',)):
        payload = dict(ok=True, results=[dict(a='泮托拉唑', b='利匹韦林', status=status, note='未能核对')],
            reason_codes=list(reasons))
        before = deepcopy(payload)
        self.acc.returned('check_drug_interactions', payload)
        self.assertEqual(payload, before)

    def item(self):
        return self.finish()['output_object']['items'][0]

    def test_uncovered_drugs_keep_the_original_judgement(self):
        for status in ('unmapped', 'out_of_library', 'insufficient'):
            with self.subTest(status=status):
                self.setUp()
                self.failed_pair(status, ())
                self.append([self.row(code='no_concern')])
                item = self.item()
                self.assertEqual(item['conclusion_code'], 'no_concern')
                self.assertFalse(any(g.startswith('reference_tool_') for g in item['gap_reasons']))

    def test_unavailable_library_is_manual_with_chinese_details(self):
        for status, reasons, text in [('db_unavailable', ['ddi_package_not_installed'], '相互作用库不可用')]:
            with self.subTest(status=status):
                self.setUp()
                self.failed_pair(status, reasons)
                self.append([self.row(code='no_concern')])
                item = self.item()
                self.assertEqual(item['conclusion_code'], 'manual_required')
                self.assertEqual(item['proposed_conclusion_code'], 'no_concern')
                self.assertIn('reference_tool_unverified', item['gap_reasons'])
                self.assertTrue(any('泮托拉唑+利匹韦林：'+text in r for r in item['review_reasons']))
                self.assertFalse(set(item['gap_reasons']) & CORRECTABLE_ITEM_GAPS)

    def checked_receipt(self, status='hit'):
        payload = dict(ok=True, results=[dict(status=status)], reason_codes=[])
        self.acc.returned('check_drug_interactions', payload)
        self.registry.delivery_windows[self.guide_ref]['source']['channel'] = 'check_drug_interactions'

    def test_checked_pair_with_own_tool_basis_keeps_no_concern(self):
        for status in ('hit', 'not_listed', 'same_ingredient'):
            with self.subTest(status=status):
                self.setUp()
                self.checked_receipt(status)
                self.append([self.row(code='no_concern')])
                self.assertEqual(self.item()['conclusion_code'], 'no_concern')

    def test_uncalled_tool_keeps_judgement_but_found_interaction_must_be_cited(self):
        self.append([self.row(code='no_concern')])
        self.assertEqual(self.item()['conclusion_code'], 'no_concern')
        self.setUp()
        self.acc.returned('check_drug_interactions', dict(ok=True, results=[dict(status='not_listed')]))
        self.append([self.row(code='no_concern')])
        self.assertEqual(self.item()['conclusion_code'], 'no_concern')
        self.setUp()
        self.acc.returned('check_drug_interactions', dict(ok=True, results=[dict(status='hit')]))
        self.append([self.row(code='no_concern')])
        self.assertEqual(self.item()['gap_reasons'], ['reference_tool_basis_missing'])

    def test_other_conclusions_and_undeclared_checks_are_unchanged(self):
        for code in ('issue', 'not_applicable', 'out_of_scope', 'manual_required', 'not_checked'):
            with self.subTest(code=code):
                self.setUp()
                self.failed_pair()
                self.append([self.row(code=code), self.row(c='c1', code='no_concern')])
                items = self.finish()['output_object']['items']
                self.assertEqual([i['conclusion_code'] for i in items[:2]], [code, 'no_concern'])
                self.assertFalse(any(g.startswith('reference_tool_') for g in items[0]['gap_reasons']))

    def test_requalification_authorization_and_saved_validation_preserve_host_gaps(self):
        self.failed_pair()
        self.append([self.row(code='no_concern')])
        report = self.finish()['output_object']
        validate_saved(report)
        before = deepcopy(self.acc.item_rows['o0', 'c0'])
        check = self.acc.item_snapshot['checks'][0]
        qualified, _ = qualify_item(before, check, before['basis'])
        self.assertEqual(qualified['gap_reasons'], before['gap_reasons'])
        self.assertEqual(qualified['review_reasons'], before['review_reasons'])
        # Reauthorization rejects one source and must keep the host observation.
        authorize_saved_sources(self.acc, checked={self.object_ref: None, self.guide_ref: 'access_changed'})
        after = self.acc.item_rows['o0', 'c0']
        self.assertEqual(after['host_reference_checks'], before['host_reference_checks'])
        self.assertIn('reference_tool_unverified', after['gap_reasons'])
        validate_saved(self.finish()['output_object'])
        for entry in (report['items'][0], report['evidence_floor']['findings'][0]):
            entry['gap_reasons'].remove('reference_tool_unverified')
        with self.assertRaisesRegex(ValueError, 'saved_reference_gaps_invalid'):
            validate_saved(report)

    def test_label_not_found_keeps_judgement_and_unusable_label_package_is_manual(self):
        self.version['output_schema']['result_contract']['checks'][0]['no_concern_requires_tools'] = ['read_drug_label']
        self.frozen_version = deepcopy(self.version)
        self.acc = self.make()
        self.acc.returned('read_drug_label', dict(ok=True, results=[], reason_codes=['no_drug_label']),
            dict(name='泮托拉唑'))
        self.append([self.row(code='no_concern')])
        self.assertEqual(self.item()['conclusion_code'], 'no_concern')
        self.acc = self.make()
        self.acc.returned('read_drug_label', dict(ok=True, results=[], reason_codes=['label_package_unavailable']),
            dict(name='泮托拉唑'))
        self.append([self.row(code='no_concern')])
        item = self.item()
        self.assertEqual(item['conclusion_code'], 'manual_required')
        self.assertTrue(any('泮托拉唑：说明书库未安装或不可用' in r for r in item['review_reasons']))

    def test_partial_tool_success_cannot_hide_an_unverified_pair(self):
        self.checked_receipt()
        self.failed_pair()
        self.append([self.row(code='no_concern')])
        item = self.item()
        self.assertEqual(item['gap_reasons'], ['reference_tool_unverified'])
        self.assertEqual(item['conclusion_code'], 'manual_required')

    def test_saved_host_observation_is_required_even_when_checks_succeeded(self):
        self.checked_receipt()
        self.append([self.row(code='no_concern')])
        report = self.finish()['output_object']
        validate_saved(report)
        report['items'][0].pop('host_reference_checks')
        with self.assertRaisesRegex(ValueError, 'saved_reference_checks_missing'):
            validate_saved(report)

    def test_package_reason_alone_and_detail_limit(self):
        self.acc.returned('check_drug_interactions', dict(ok=True, results=[], reason_codes=['ddi_package_hash_mismatch']))
        for i in range(12):
            self.acc.returned('check_drug_interactions', dict(ok=True,
                results=[dict(a=f'药{i}', b='药乙', status='db_unavailable', note='未能核对')]))
        self.append([self.row(code='no_concern')])
        reason = next(r for r in self.item()['review_reasons'] if '药0+' in r)
        self.assertIn('相互作用库哈希不符', reason)
        self.assertIn('等 3 对', reason)
        self.assertNotIn('药9+', reason)

    def test_declaration_normalizes_duplicates_and_rejects_invalid_tools(self):
        check = self.version['output_schema']['result_contract']['checks'][0]
        check['no_concern_requires_tools'] *= 2
        normalized = declaration(self.version)['checks'][0]
        self.assertEqual(normalized['no_concern_requires_tools'], ['check_drug_interactions'])
        table_check = table_declaration([normalized], description='检查')['checks'][0]
        self.assertEqual(table_check['no_concern_requires_tools'], ['check_drug_interactions'])
        for bad in ([], ['search_skill_kb'], ['invalid'], 'read_drug_label', [None]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                check['no_concern_requires_tools'] = bad
                declaration(self.version)
            with self.assertRaises(ValueError):
                table_declaration([check], description='检查')
