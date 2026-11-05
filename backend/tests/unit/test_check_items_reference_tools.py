"""Reference libraries only enhance: an unusable library or an uncited found interaction
qualifies a dependent no-concern item; uncovered drugs and uncalled tools keep it."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from tests.unit import test_check_items_contract as fixture
from tests.unit import test_table_check_items as table_fixture
from app.services.check_items_contract import (declaration, validate_saved, authorize_saved_sources,
    CORRECTABLE_ITEM_GAPS, table_declaration)
from app.services.evidence_floor_service import qualify_item


class ReferenceToolTableCorrection(unittest.TestCase):
    """Exercise append/one full resubmission/final sealing with real sent windows."""

    def setUp(self):
        from app.services.check_items_contract import bind_table_input, authorize_source
        from app.services.structured_table_result_service import TableRowAccumulator
        f = self.f = table_fixture.TableItems()
        f.setUp()
        self.addCleanup(f.doCleanups)
        checks = f.version['output_schema']['result_contract']['checks']
        checks[:] = checks[:1]
        checks[0]['no_concern_requires_tools'] = ['check_drug_interactions']
        f.acc = TableRowAccumulator(run_id='run', item_contract=declaration(f.version))
        message = bind_table_input(f.acc, f.obj, conn=None, user_id='actor', budget=f.budget,
            steps=f.steps, version_id='sv', revalidate=lambda: f.obj)
        f.registry = f.acc.registry
        f.refs = list(f.registry.delivery_windows)
        f.budget.input_sent([message])
        self.ref = 'r_synthetic_ddi'
        text = '合成参考资料：两药联用需核对。'
        f.registry.prepare_window(self.ref, start=0, end=len(text), text=text,
            source=dict(source_ref=self.ref, source_kind='reference', source_role='reference',
                origin_run_id='run', runtime_owner='tool_runtime', document_id='synthetic-doc',
                page_no=1, channel='check_drug_interactions'))
        f.registry.return_window(self.ref)
        f.registry.send_window(self.ref, 0, text)
        self.enterContext(patch('app.services.check_items_contract.authorize_source',
            side_effect=lambda source, *a, **kw: None if source['source_role'] == 'reference'
                        else authorize_source(source, *a, **kw)))

    def observe(self, status='hit'):
        self.f.acc.returned('check_drug_interactions', dict(ok=True,
            results=[dict(a='合成药A', b='合成药B', status=status, note='合成观测')]))

    def cited_row(self):
        return self.f.row(basis=[self.f.claim(), self.f.claim(self.ref)])

    def report(self):
        report = self.f.finish()['output_object']
        validate_saved(report)
        return report

    def test_hit_is_detected_at_append_and_offers_specific_correction(self):
        self.observe()
        receipt = self.f.append([self.f.row(reason='【未见可疑】已查参考资料 [['+self.ref+']]')])
        item = self.f.acc.item_rows['one', 'c0']
        self.assertEqual(item['conclusion_code'], 'manual_required')
        self.assertEqual(item['gap_reasons'], ['reference_tool_basis_missing'])
        self.assertTrue(item['host_reference_checks']['check_drug_interactions']['hit'])
        correction = receipt['correction_rows'][0]
        self.assertEqual(correction['gap_codes'], ['reference_tool_basis_missing'])
        hint = correction['gaps'][0]['fix']
        for text in ('check_drug_interactions', '返回编号', 'source_ref', 'quote', 'basis', '需人工'):
            self.assertIn(text, hint)
        self.assertEqual(receipt['correction_counts']['reference_tool_basis_missing'],
            dict(offered=1, attempts=0, successes=0))

    def test_successful_correction_completes_and_counts_once(self):
        self.observe()
        first = self.f.row()
        self.f.append([first])
        receipt = self.f.append([self.cited_row()])
        self.assertEqual(receipt['correction_rows'], [])
        self.assertEqual(receipt['correction_counts']['reference_tool_basis_missing'],
            dict(offered=1, attempts=1, successes=1))
        report = self.report()
        self.assertEqual(report['completion']['status'], 'complete')
        self.assertEqual(report['items'][0]['conclusion_code'], 'no_concern')
        self.assertEqual(report['items'][0]['gap_reasons'], [])
        self.assertEqual(report['completion']['correction_counts'], receipt['correction_counts'])

    def test_unchanged_reference_correction_is_abandoned_and_counts_once(self):
        self.observe()
        first = self.f.row()
        self.f.append([first])
        receipt = self.f.append([first])
        self.assertEqual(receipt['correction_rows'], [])
        counts = dict(offered=1, attempts=1, successes=0)
        self.assertEqual(receipt['correction_counts']['reference_tool_basis_missing'], counts)
        self.assertTrue(self.f.acc.can_finish_items())
        replay = self.f.append([first])
        self.assertEqual(replay['correction_counts']['reference_tool_basis_missing'], counts)
        item = self.report()['items'][0]
        self.assertEqual(item['conclusion_code'], 'manual_required')
        self.assertEqual(item['gap_reasons'], ['reference_tool_basis_missing'])
        later = self.f.append([self.cited_row()])
        self.assertEqual(later['rejected_rows'][0]['code'], 'duplicate_pair')
        self.assertEqual(later['correction_counts']['reference_tool_basis_missing'], counts)

    def test_failed_correction_stays_manual_without_second_chance(self):
        self.observe()
        self.f.append([self.f.row()])
        receipt = self.f.append([self.f.row(reason='【未见可疑】仍只在理由引用 [['+self.ref+']]')])
        self.assertEqual(receipt['correction_rows'], [])
        self.assertEqual(receipt['correction_counts']['reference_tool_basis_missing'],
            dict(offered=1, attempts=1, successes=0))
        report = self.report()
        self.assertEqual(report['completion']['status'], 'not_completed')
        self.assertEqual(report['items'][0]['gap_reasons'], ['reference_tool_basis_missing'])
        self.assertEqual(report['items'][0]['conclusion_code'], 'manual_required')
        third = self.f.append([self.cited_row()])
        self.assertEqual(third['rejected_rows'][0]['code'], 'duplicate_pair')
        self.assertEqual(third['correction_rows'], [])
        self.assertEqual(third['correction_counts'], receipt['correction_counts'])

    def test_no_hit_or_uncalled_tool_does_not_offer_correction(self):
        for status in ('not_listed', 'unmapped', 'out_of_library', 'insufficient'):
            self.observe(status)
        receipt = self.f.append([self.f.row()])
        self.assertEqual(receipt['correction_rows'], [])
        self.assertEqual(receipt['correction_counts'], {})
        self.assertEqual(self.report()['completion']['status'], 'complete')

    def test_unverified_library_is_manual_and_not_correctable(self):
        self.observe('db_unavailable')
        receipt = self.f.append([self.f.row()])
        self.assertEqual(receipt['correction_rows'], [])
        self.assertEqual(receipt['correction_counts'], {})
        item = self.report()['items'][0]
        self.assertEqual(item['conclusion_code'], 'manual_required')
        self.assertEqual(item['gap_reasons'], ['reference_tool_unverified'])

    def test_hit_after_submission_is_still_detected_only_at_finish(self):
        receipt = self.f.append([self.f.row()])
        self.assertEqual(receipt['correction_rows'], [])
        before = deepcopy(self.f.acc.item_rows['one', 'c0']['host_reference_checks'])
        self.observe()
        self.assertEqual(self.f.acc.item_rows['one', 'c0']['host_reference_checks'], before)
        report = self.report()
        self.assertEqual(report['items'][0]['gap_reasons'], ['reference_tool_basis_missing'])
        self.assertEqual(report['items'][0]['conclusion_code'], 'manual_required')
        self.assertEqual(report['completion']['correction_counts'], {})

    def test_manual_alternative_clears_gap_but_keeps_manual_result(self):
        self.observe()
        self.f.append([self.f.row()])
        receipt = self.f.append([self.f.row(code='manual_required', reason='【需人工】无法引用工具回执')])
        self.assertEqual(receipt['correction_rows'], [])
        self.assertEqual(receipt['correction_counts']['reference_tool_basis_missing'],
            dict(offered=1, attempts=1, successes=1))
        item = self.report()['items'][0]
        self.assertEqual(item['conclusion_code'], 'manual_required')
        self.assertNotIn('reference_tool_basis_missing', item['gap_reasons'])

    def test_correction_rechecks_all_evidence(self):
        self.observe()
        self.f.append([self.f.row()])
        row = self.cited_row()
        row['basis'][1]['quote'] = '未实际交付的合成原文'
        receipt = self.f.append([row])
        self.assertEqual(receipt['correction_rows'][0]['gap_codes'], ['citation_rejected'])
        self.assertEqual(receipt['correction_counts']['reference_tool_basis_missing']['successes'], 0)
        self.assertIn('citation_rejected', self.report()['items'][0]['gap_reasons'])
        receipt = self.f.append([self.cited_row()])
        self.assertEqual(receipt['correction_rows'], [])
        self.assertEqual(receipt['correction_counts']['reference_tool_basis_missing'], dict(offered=1, attempts=1, successes=0))
        self.assertEqual(receipt['correction_counts']['citation_rejected'], dict(offered=1, attempts=1, successes=1))
        self.assertEqual(self.report()['items'][0]['conclusion_code'], 'no_concern')

    def test_rule_correction_then_missing_tool_basis_gets_another_attempt(self):
        # dfbce8fd shape: rule correction exposes a missing interaction receipt.
        rule = '合成规则：此条件下应判未见可疑。'
        calls = []
        def reviewer(messages):
            calls.append(messages)
            return dict(content=json.dumps(dict(items=[dict(key='item0', deciding_rule=rule,
                rule_conclusion='未见可疑', why='合成规则矛盾')])))
        self.f.acc.reviewer, self.f.acc.review_rules = reviewer, rule
        self.observe()
        receipt = self.f.append([self.f.row(code='issue', basis=self.cited_row()['basis'])])
        self.assertEqual(receipt['correction_rows'][0]['gap_codes'], ['rule_inconsistent'])
        receipt = self.f.append([self.f.row()])
        self.assertEqual(receipt['correction_rows'][0]['gap_codes'], ['reference_tool_basis_missing'])
        self.assertFalse(self.f.acc.can_finish_items())
        receipt = self.f.append([self.cited_row()])
        self.assertEqual(receipt['correction_rows'], [])
        self.assertEqual(receipt['correction_counts'], {
            g: dict(offered=1, attempts=1, successes=1) for g in ('rule_inconsistent', 'reference_tool_basis_missing')})
        self.assertEqual(self.report()['items'][0]['conclusion_code'], 'no_concern')
        self.assertEqual(len(calls), 1)
        self.assertTrue(self.f.acc.can_finish_items())

    def test_basis_correction_does_not_clear_unverified_library(self):
        self.observe()
        self.observe('db_unavailable')
        receipt = self.f.append([self.f.row()])
        self.assertEqual(receipt['correction_rows'][0]['gap_codes'], ['reference_tool_basis_missing'])
        self.assertNotIn('reference_tool_unverified', receipt['correction_counts'])
        receipt = self.f.append([self.cited_row()])
        self.assertEqual(receipt['correction_rows'], [])
        self.assertNotIn('reference_tool_unverified', receipt['correction_counts'])
        item = self.report()['items'][0]
        self.assertEqual(item['conclusion_code'], 'manual_required')
        self.assertEqual(item['gap_reasons'], ['reference_tool_unverified'])

    def test_final_observations_override_successful_correction(self):
        self.observe()
        self.f.append([self.f.row()])
        self.f.append([self.cited_row()])
        self.observe('db_unavailable')
        report = self.report()
        self.assertEqual(report['items'][0]['gap_reasons'], ['reference_tool_unverified'])
        self.assertEqual(report['items'][0]['conclusion_code'], 'manual_required')
        self.assertEqual(report['completion']['correction_counts']['reference_tool_basis_missing'],
            dict(offered=1, attempts=1, successes=1))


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
