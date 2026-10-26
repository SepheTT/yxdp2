"""Delivered-only reason recovery and local citation failures, no model calls."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import unittest
from unittest.mock import patch

from app.services.check_items_contract import ItemIdentityError, authorize_source, LABELS
from app.services.tool_runtime.table_rows_tool import builder
from tests.unit import test_check_items_contract as items_fixture
from tests.unit import test_patient_record_tool_catalog as catalog_fixture


class BasisIdentityTests(unittest.TestCase):
    def setUp(self):
        items_fixture.CheckItemsTests.setUp(self)
        self.delivery.expected['o0']['name'] = '合成'
        for key in ('o1', 'o2'):
            self.delivery.expected[key]['name'] = '另一对象' + key
        self.acc = self.make()
    make = items_fixture.CheckItemsTests.make
    window = items_fixture.CheckItemsTests.window
    claim = items_fixture.CheckItemsTests.claim
    def row(self, *args, **fields):
        reason = fields.pop('reason', None)
        result = items_fixture.CheckItemsTests.row(self, *args, **fields)
        if reason is not None:
            result['cells']['reason'] = '【'+LABELS[result['cells']['conclusion_code']]+'】'+reason if reason else reason
        return result
    append = items_fixture.CheckItemsTests.append
    finish = items_fixture.CheckItemsTests.finish

    def test_reason_quote_recovers_delivered_object_for_scope_codes(self):
        text = '合成药物 2 g 外用 qd'
        ref = self.window('object', text, start=25, source_kind='record')
        for code in ('not_applicable', 'out_of_scope'):
            self.acc = self.make()
            self.append([self.row(code=code, basis=[], reason=f'对象原文为“{text}”，本项不适用。')])
            item = self.finish()['output_object']['items'][0]
            self.assertEqual(item['conclusion_code'], code)
            self.assertEqual(item['basis_status']['reference_original'], 'not_required')
            basis = item['basis'][0]
            self.assertEqual((basis['source_ref'], basis['quote'], basis['start']), (ref, text, 25))
            self.assertEqual(basis['derived_from'], 'reason_delivered_quote')

    def test_reason_recovery_never_supplies_reference_role(self):
        text = self.registry.delivery_windows[self.object_ref]['text']
        self.append([self.row(code='no_concern', basis=[], reason=f'对象原文“{text}”')])
        item = self.acc.item_rows['o0', 'c0']
        self.assertEqual(item['basis_status']['object_original'], 'verified')
        self.assertEqual(item['conclusion_code'], 'manual_required')
        self.assertIn('reference_original_basis_missing', item['gap_reasons'])

    def test_unquoted_whole_sent_original_can_be_recovered(self):
        text = self.registry.delivery_windows[self.object_ref]['text']
        self.append([self.row(code='not_applicable', basis=[], reason='对象原文：' + text + '本项范围外')])
        self.assertEqual(self.acc.item_rows['o0', 'c0']['conclusion_code'], 'not_applicable')

    def test_duplicate_occurrence_and_shortened_quote_remain_manual(self):
        self.delivery.expected['o1']['name'] = '合成'
        self.delivery.expected['o1']['sources'] = deepcopy(self.delivery.expected['o0']['sources'])
        self.acc = self.make()
        text = self.registry.delivery_windows[self.object_ref]['text']
        self.append([self.row(code='not_applicable', basis=[], reason=f'对象原文“{text}”')])
        self.assertEqual(self.acc.item_rows['o0', 'c0']['basis'], [])

    def test_final_local_recheck_downgrades_only_saved_item_without_rematching(self):
        valid = self.window('object', '另一对象原文', source_kind='record')
        self.append([self.row(code='not_applicable', basis=[self.claim(self.object_ref)]),
                     self.row('o1', code='not_applicable', basis=[self.claim(valid)])])
        self.authorize.side_effect = lambda source, ref, **kw: 'record_identity_missing' if ref == self.object_ref else None
        with patch('app.services.check_items_contract.item_quote_supported', side_effect=AssertionError('rematched')):
            report = self.finish()['output_object']
        self.assertEqual(report['items'][0]['conclusion_code'], 'manual_required')
        self.assertEqual(report['items'][0]['basis'], [])
        self.assertEqual(report['items'][2]['conclusion_code'], 'not_applicable')

    def test_malformed_sent_range_is_local_citation_gap(self):
        self.registry.delivery_windows[self.object_ref]['sent_ranges'] = [['bad', 9]]
        self.append([self.row(code='not_applicable', basis=[self.claim(self.object_ref)])])
        self.assertEqual(self.finish()['output_object']['items'][0]['conclusion_code'], 'manual_required')

    def test_reason_fake_quote_does_not_recover_partial_name_or_wrong_dose(self):
        self.window('object', '合成药物 100 mg qd', source_kind='record')
        for text in ('合成药物 10 mg qd', '合成药物 100 mg bid', '合成药物 100 mg qd 另加虚构药物'):
            self.acc = self.make()
            self.append([self.row(code='not_applicable', basis=[], reason=f'对象原文“{text}”')])
            self.assertEqual(self.acc.item_rows['o0', 'c0']['basis'], [])

    def test_short_quote_matches_later_whole_token_not_first_embedded_one(self):
        ref = self.window('object', '处方日期：2026-01-02；数量：2；包装：盒', start=40, source_kind='record')
        self.append([self.row(code='issue', basis=[dict(source_ref=ref, quote='2'), self.claim(self.guide_ref)])])
        item = self.acc.item_rows['o0', 'c0']
        self.assertEqual(item['conclusion_code'], 'issue')
        self.assertEqual(item['rejected_citations'], [])
        basis = next(b for b in item['basis'] if b['source_ref'] == ref)
        self.assertEqual(basis['start'], 40 + len('处方日期：2026-01-02；数量：'))
        for quote in ('0', '1'):  # only ever inside 2026 / 01 / 02: still not a whole token
            self.acc = self.make()
            self.append([self.row(code='issue', basis=[dict(source_ref=ref, quote=quote), self.claim(self.guide_ref)])])
            self.assertEqual(self.acc.item_rows['o0', 'c0']['conclusion_code'], 'manual_required')

    def test_reason_returned_unsent_gaps_and_other_object_are_not_basis(self):
        for mode in ('unsent', 'gap', 'other', 'reference'):
            self.acc = self.make()
            text = '合成对象药物 100 mg qd'
            ref = self.window('reference' if mode == 'reference' else 'object', text,
                              sent=mode not in ('unsent', 'gap'), source_kind='record')
            if mode == 'gap':
                self.registry.send_window(ref, 0, text[:4])
                self.registry.send_window(ref, 6, text[6:])
            if mode == 'other':
                self.registry.delivery_windows[ref]['source']['unit_id'] = 'foreign-unit'
            self.append([self.row(code='not_applicable', basis=[], reason=f'对象原文“{text}”')])
            with self.subTest(mode=mode):
                self.assertEqual(self.acc.item_rows['o0', 'c0']['basis'], [])

    def test_reason_recovery_preserves_explicit_bad_claim(self):
        text = self.registry.delivery_windows[self.object_ref]['text']
        self.append([self.row(code='not_applicable', basis=[dict(source_ref='fake', quote='虚构')],
                              reason=f'对象原文“{text}”')])
        item = self.acc.item_rows['o0', 'c0']
        self.assertEqual(item['conclusion_code'], 'manual_required')
        self.assertIn('citation_rejected', item['gap_reasons'])

    def test_missing_projected_identity_is_local_and_later_item_finishes(self):
        self.authorize.side_effect = authorize_source
        self.unknown.return_value = (deepcopy(self.registry.delivery_windows[self.object_ref]['source']), None)
        self.registry.delivery_windows[self.object_ref]['source'].pop('parse_run_id')
        valid = self.window('object', '另一对象原文', source_kind='record')
        self.append([self.row(code='not_applicable', basis=[self.claim(self.object_ref)]),
                     self.row('o1', code='not_applicable', basis=[self.claim(valid)])])
        report = self.finish()['output_object']
        self.assertEqual(report['completion']['model_submitted_pairs'], 2)
        self.assertEqual(report['items'][0]['conclusion_code'], 'manual_required')
        self.assertEqual(report['items'][0]['rejected_citations'][0]['code'], 'record_identity_missing')
        self.assertEqual(report['items'][2]['conclusion_code'], 'not_applicable')

    def test_local_record_receipt_errors_reject_only_claim(self):
        self.authorize.side_effect = authorize_source
        for error in ('locator_or_quality_missing', 'candidate_not_citable', 'receipt_shape_invalid',
                      'incorrect_explicit_range', 'ref_not_delivered'):
            self.acc = self.make()
            self.unknown.return_value = (None, error)
            self.append([self.row(basis=[self.claim(self.object_ref)])])
            item = self.finish()['output_object']['items'][0]
            self.assertEqual(item['conclusion_code'], 'manual_required')
            self.assertEqual(item['rejected_citations'][0]['code'], error)

    def test_real_identity_permission_and_version_failures_remain_fatal(self):
        self.authorize.side_effect = authorize_source
        for error in ('frozen_identity_mismatch', 'frozen_document_mismatch', 'PATIENT_RECORD_SCOPE_INVALID',
                      'PATIENT_RECORD_VERSION_VOIDED', 'PATIENT_RECORD_ACTOR_INACTIVE',
                      'PATIENT_RECORD_CONTENT_CHANGED_RETRY'):
            self.acc = self.make()
            self.unknown.return_value = (None, error)
            with self.subTest(error=error), self.assertRaises(ItemIdentityError):
                self.append([self.row(), self.row('o1')])
            self.assertFalse(self.acc.item_rows)
        self.unknown.return_value = (None, None)
        for key in ('encounter_id', 'version_id', 'parse_run_id'):
            source = self.registry.delivery_windows[self.object_ref]['source']
            old = source[key]
            source[key] = 'foreign'
            with self.subTest(key=key), self.assertRaises(ItemIdentityError):
                self.append([self.row()])
            source[key] = old

    def test_fatal_identity_diagnostics_include_pair_and_ref(self):
        self.authorize.side_effect = authorize_source
        self.registry.delivery_windows[self.object_ref]['source']['version_id'] = 'foreign'
        with self.assertRaises(ItemIdentityError) as raised:
            self.append([self.row()])
        self.assertEqual(raised.exception.details, dict(source_ref=self.object_ref,
            mismatched_fields=['version_id'], object_id='o0', check_id='c0', row_index=0))

    def test_item_schema_requires_object_basis_and_explains_scope(self):
        schema = builder(self.acc.item_contract).schema['function']
        basis = schema['parameters']['properties']['rows']['items']['properties']['basis']
        self.assertIn('对象原文', basis['description'])
        self.assertIn('不适用', basis['description'])
        self.assertEqual(basis['items']['required'], ['source_ref', 'quote'])


class OriginalProjectionTests(unittest.TestCase):
    setUp = catalog_fixture.CatalogTests.setUp
    write = catalog_fixture.CatalogTests.write
    fetch = catalog_fixture.CatalogTests.fetch

    def test_slim_original_keeps_identity_for_delivery_and_item_authorization(self):
        from app.services.tool_runtime import patient_record_tool_catalog as catalog
        from app.services import patient_record_tools as tools
        from app.services.tool_runtime.document_delivery import DocumentDelivery
        from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB
        page = dict(page=dict(status='success', quality_grade='较可靠'),
                    units=[dict(unit_id='unit', full_text='合成药物 100 mg qd', page_no=1)])
        with patch.object(tools.access, 'page_content', return_value=page):
            payload = catalog.execute_general_tool(None, 'run', 'patient_record_read_original', dict(page_no=1))
        from app.services.patient_record_slim_tools import full_source
        # The model view states record identity once per response; the host re-attaches it.
        source = full_source(payload, payload['items'][0]['source'])
        for key in ('encounter_id', 'version_id', 'parse_run_id'):
            self.assertNotIn(key, payload['items'][0]['source'])
            self.assertEqual(source[key], self.ctx[key])
        registry = HostReceiptRegistry(request_id='run', run_id='run', scope=SCOPE_SKILL_KB)
        registry.windowed_delivery = True
        delivery = DocumentDelivery(registry, None, [])
        delivery.returned('patient_record_read_original', payload)
        ref = source['source_ref']
        self.assertIsNone(authorize_source(registry.delivery_windows[ref]['source'], ref,
            registry=registry, run_id='run', context=self.ctx, conn=None, delivery=delivery))
