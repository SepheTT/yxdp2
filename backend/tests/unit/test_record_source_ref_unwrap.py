"""Record citation IDs wrapped in page/line text: unwrap one exact receipt, check it fully."""
from tests.support import test_env  # noqa: F401
import json
import unittest
from unittest.mock import MagicMock, patch
from fastapi import HTTPException

from app.services import patient_record_result_contract as gate, patient_record_qa_evidence as evidence
from app.services.material_blocks.assembly import DeliverySet
from app.services.skill_result_view_service import silent_warning

RECEIPT = '3f2a9c1e-7b4d-4e8a-9c21-5d6e7f8a9b0c'
SECOND = '8d1e2f3a-4b5c-4d6e-8f70-81a2b3c4d5e6'
UNSENT = 'aa11bb22-cc33-4d44-8e55-66ff77aa88bb'
FOREIGN = '0b1c2d3e-4f50-4a61-9b72-c3d4e5f60718'
MISSING = 'deadbeef-0000-4000-8000-000000000000'
TEXTS = {
    'medication': '头孢呋辛钠 1.5g 静滴 q8h',
    'other': '收费项目：一次性输液器 2 个',
    'lab': '血肌酐 132 μmol/L',
}


class SourceRefUnwrap(unittest.TestCase):
    def setUp(self):
        self.context = dict(general_run_id='run', user_id='owner', qa_run_id='qa', encounter_id='e', version_id='v',
                            parse_run_id='p', document_id='d')
        self.sources = {ref: self.source(ref, text) for ref, text in
                        ((RECEIPT, TEXTS['medication']), (SECOND, TEXTS['other']), (UNSENT, TEXTS['lab']))}
        def receipt_context(conn, run_id, ref):
            if ref not in self.sources:
                raise HTTPException(status_code=409, detail='PATIENT_RECORD_SOURCE_INVALID')
            return self.context, {}, {}
        foreign = lambda conn, sql, params: {'source_ref': FOREIGN} if params == (FOREIGN,) else None
        patches = [patch.object(gate.contexts, 'start_run_context', return_value=(self.context, {}, {})),
                   patch.object(gate.contexts, 'receipt_context', side_effect=receipt_context),
                   patch.object(gate.evidence, 'lookup', side_effect=lambda conn, ctx, ref: self.sources.get(ref)),
                   patch('app.core.database.fetch_one', side_effect=foreign),
                   patch('app.services.material_blocks.supplements.frozen_inputs', return_value=[])]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.delivery = self.make_delivery()

    def source(self, ref, text):
        return dict(source_ref=ref, **self.context, returned_to='owner', returned=True, citation_eligible=True,
                    upload_document_id='d', start=0, end=len(text), excerpt=text,
                    content_hash=evidence.digest(text), page_no=187, original_page_url='/page/187', quality='good')

    def make_delivery(self, *, scope=True):
        delivery = DeliverySet(self.context)
        delivery.skill_defined_scope = scope
        delivery.output_finish_reason = 'stop'
        for ref in (RECEIPT, SECOND):
            delivery.ranges[ref] = [(0, len(self.sources[ref]['excerpt']))]
        return delivery

    @staticmethod
    def report(*fact_refs, dimension='medication'):
        return {'facts': [dict(fact_id=f'f{i+1}', dimension=dimension, record_refs=refs)
                          for i, refs in enumerate(fact_refs)], 'issues': [], 'gaps': []}

    def run_gate(self, report, delivery='default'):
        delivery = self.delivery if delivery == 'default' else delivery
        return gate.validate_report(MagicMock(), 'run', json.dumps(report), None, model_delivery=delivery)

    def verified(self, result):
        return [f for f in result['output_object']['facts'] if f['record_evidence_status'] == 'verified']

    def assert_rejected(self, result, reason, original):
        rejections = [r for r in result['audit']['rejections'] if r['path'].startswith('facts[') and 'source_ref' in r]
        self.assertEqual([(r['reason'], r['source_ref']) for r in rejections], [(reason, original)], result['audit'])
        self.assertEqual(self.verified(result), [])
        self.assertNotIn('source_ref_unwrapped', result['audit']['warnings'])
        self.assertNotIn('source_ref_unwrapped_count', result['audit'])

    def assert_unwrapped(self, result, refs, count=1):
        facts = self.verified(result)
        self.assertEqual([r['source_ref'] for f in facts for r in f['record_refs']], refs, result['audit'])
        self.assertEqual(result['audit']['warnings'].count('source_ref_unwrapped'), 1)
        self.assertEqual(result['audit']['source_ref_unwrapped_count'], count)
        self.assertEqual(result['audit']['rejections'], [])
        self.assertEqual(result['output_object']['record_evidence_status'], 'verified')

    def test_page_line_and_number_prefix_wrappers_verify(self):  # 1, 2
        for wrapped in (f'page_no=187, source_line={RECEIPT}', f'420:{RECEIPT}'):
            with self.subTest(wrapped=wrapped):
                self.assert_unwrapped(self.run_gate(self.report([{'source_ref': wrapped}])), [RECEIPT])

    def test_many_wrapped_claims_count_each_once_and_warn_once(self):  # 3 + multi-window
        self.delivery.ranges[RECEIPT] = [(0, 4), (8, 12)]  # two separate delivered windows of one receipt
        report = self.report([{'source_ref': f'p1 {RECEIPT}'}], [{'source_ref': f'420:{SECOND}'}],
                             [{'source_ref': f'line {SECOND}'}, {'source_ref': SECOND}])
        result = self.run_gate(report)
        refs = [(r['source_ref'], r['start'], r['end']) for f in self.verified(result) for r in f['record_refs']]
        self.assertEqual(refs, [(RECEIPT, 0, 4), (RECEIPT, 8, 12), (SECOND, 0, len(TEXTS['other'])),
                                (SECOND, 0, len(TEXTS['other'])), (SECOND, 0, len(TEXTS['other']))])
        self.assertEqual(result['audit']['warnings'].count('source_ref_unwrapped'), 1)
        self.assertEqual(result['audit']['source_ref_unwrapped_count'], 3)

    def test_wrappers_without_one_exact_lowercase_id_stay_rejected(self):  # 4, 5, 6, 10, 11 + P1-2
        upper = RECEIPT.upper()
        mixed = RECEIPT[:9] + RECEIPT[9:].upper()
        for wrapped in ('page_no=12', '入院记录 p4–5', '3:blocks:7',
                        f'page_no=187, source_line={RECEIPT[:-1]}', f'page_no=187, source_line={RECEIPT}0',
                        f'{RECEIPT} {SECOND}', f'{RECEIPT},{RECEIPT}', f'a{RECEIPT}', f'{RECEIPT}-1',
                        f'page {upper}', f'{RECEIPT} {upper}', f'{RECEIPT} {mixed}', f'{SECOND} {mixed}'):
            with self.subTest(wrapped=wrapped):
                self.assert_rejected(self.run_gate(self.report([{'source_ref': wrapped}])),
                                     'PATIENT_RECORD_SOURCE_INVALID', wrapped)

    def test_wrapped_foreign_receipt_is_removed_locally(self):  # 7, review P1 ① ②
        wrapped = f'page_no=9, source_line={FOREIGN}'
        result = self.run_gate(self.report([{'source_ref': wrapped}], [{'source_ref': RECEIPT}]))
        rejections = [r for r in result['audit']['rejections'] if 'source_ref' in r]
        self.assertEqual(rejections, [{'path': 'facts[0]', 'reason': 'PATIENT_RECORD_SOURCE_INVALID',
                                       'source_ref': wrapped}])
        self.assertEqual([f['fact_id'] for f in self.verified(result)], ['f2'])
        self.assertEqual(result['status'], 'success')
        self.assertEqual(result['output_object']['record_evidence_status'], 'partial')
        self.assertNotIn('source_ref_unwrapped', result['audit']['warnings'])
        self.assertNotIn('source_ref_unwrapped_count', result['audit'])

    def test_this_run_receipt_with_other_frozen_identity_still_blocks(self):  # review P1 ③
        self.sources[UNSENT]['version_id'] = 'other-version'
        self.delivery.ranges[UNSENT] = [(0, len(TEXTS['lab']))]
        wrapped = f'page_no=1, source_line={UNSENT}'
        result = self.run_gate(self.report([{'source_ref': wrapped}], [{'source_ref': RECEIPT}]))
        self.assertIn({'path': 'facts[0]', 'reason': 'frozen_identity_mismatch', 'source_ref': wrapped},
                      result['audit']['rejections'])
        self.assertEqual((result['status'], result['output_object']['record_evidence_status']), ('failed', 'blocked'))
        self.assertNotIn('source_ref_unwrapped_count', result['audit'])

    def test_bare_foreign_receipt_keeps_baseline_behaviour(self):  # review P1 ④
        report = self.report([{'source_ref': FOREIGN}], [{'source_ref': RECEIPT}])
        result = self.run_gate(report)
        with patch.object(gate, '_unwrapped_record_claim', return_value=None):
            baseline = self.run_gate(report)
        self.assertEqual(result, baseline)
        self.assertIn({'path': 'facts[0]', 'reason': 'frozen_identity_mismatch', 'source_ref': FOREIGN},
                      result['audit']['rejections'])
        self.assertEqual((result['status'], result['output_object']['record_evidence_status']), ('failed', 'blocked'))

    def test_subrange_across_delivery_gap_is_rejected(self):  # review P2
        self.delivery.ranges[RECEIPT] = [(0, 4), (8, 12)]
        wrapped = f'page_no=187, source_line={RECEIPT}'
        result = self.run_gate(self.report([{'source_ref': wrapped, 'subrange': {'start': 2, 'end': 10}}]))
        self.assert_rejected(result, 'ref_not_delivered_to_model', wrapped)

    def test_one_fact_with_one_good_and_one_failed_wrapped_ref(self):  # review P2: ref-level count
        good, bad = f'p1 {RECEIPT}', f'page_no=1, source_line={UNSENT}'
        result = self.run_gate(self.report([{'source_ref': good}, {'source_ref': bad}]))
        self.assertEqual(self.verified(result), [])  # the fact needs every ref; it is removed as before
        self.assertEqual([(r['reason'], r['source_ref']) for r in result['audit']['rejections'] if 'source_ref' in r],
                         [('ref_not_delivered_to_model', bad)])
        self.assertEqual(result['audit']['source_ref_unwrapped_count'], 1)
        self.assertEqual(result['audit']['warnings'].count('source_ref_unwrapped'), 1)

    def test_unknown_id_and_undelivered_receipt_stay_rejected(self):  # 8, 9
        for wrapped, reason in ((f'page_no=1, source_line={MISSING}', 'PATIENT_RECORD_SOURCE_INVALID'),
                                (f'page_no=1, source_line={UNSENT}', 'ref_not_delivered_to_model')):
            with self.subTest(reason=reason):
                result = self.run_gate(self.report([{'source_ref': wrapped, 'subrange': {'start': 0, 'end': 3}}]))
                self.assert_rejected(result, reason, wrapped)

    def test_explicit_subrange_is_kept_and_checked(self):  # 12
        wrapped = f'page_no=187, source_line={RECEIPT}'
        good = self.run_gate(self.report([{'source_ref': wrapped, 'subrange': {'start': 0, 'end': 5}}]))
        self.assert_unwrapped(good, [RECEIPT])
        self.assertEqual(self.verified(good)[0]['record_refs'][0]['excerpt'], TEXTS['medication'][:5])
        self.delivery.ranges[RECEIPT] = [(0, 5)]
        outside = self.run_gate(self.report([{'source_ref': wrapped, 'subrange': {'start': 3, 'end': 9}}]))
        self.assert_rejected(outside, 'ref_not_delivered_to_model', wrapped)
        beyond = self.run_gate(self.report([{'source_ref': wrapped, 'subrange': {'start': 0, 'end': 999}}]))
        self.assertEqual(self.verified(beyond), [])
        self.assertEqual([r['source_ref'] for r in beyond['audit']['rejections'] if 'source_ref' in r], [wrapped])

    def test_supplement_refs_are_not_unwrapped(self):  # 13
        for ref in ('sup_abc', f'sup_{RECEIPT}', f'page=3 sup_xyz'):
            with self.subTest(ref=ref), patch('app.services.material_blocks.supplements.resolve_ref',
                                              return_value=(None, 'supplement_ref_invalid')) as resolved:
                result = self.run_gate(self.report([{'source_ref': ref}]))
                self.assertNotIn('source_ref_unwrapped', result['audit']['warnings'])
                if ref.startswith('sup_'):
                    resolved.assert_called()
                    self.assertEqual(resolved.call_args.args[2]['source_ref'], ref)

    def test_bare_id_matches_baseline_without_warning(self):  # 14
        report = self.report([{'source_ref': RECEIPT}])
        result = self.run_gate(report)
        with patch.object(gate, '_unwrapped_record_claim', return_value=None):
            baseline = self.run_gate(report)
        self.assertEqual(result, baseline)
        self.assertNotIn('source_ref_unwrapped', result['audit']['warnings'])
        self.assertEqual(len(self.verified(result)), 1)

    def test_rejection_keeps_model_string_and_draft_is_untouched(self):  # 15
        wrapped = f'page_no=1, source_line={UNSENT}'
        report = self.report([{'source_ref': wrapped}])
        result = self.run_gate(report)
        self.assertEqual(report['facts'][0]['record_refs'], [{'source_ref': wrapped}])
        self.assertEqual(result['audit']['rejections'][0]['source_ref'], wrapped)

    def test_three_object_kinds_unwrap_the_same_way(self):  # 16 medication / charge / lab
        self.delivery.ranges[UNSENT] = [(0, len(TEXTS['lab']))]
        for ref, dimension in ((RECEIPT, 'medication'), (SECOND, 'other'), (UNSENT, 'lab')):
            with self.subTest(dimension=dimension):
                result = self.run_gate(self.report([{'source_ref': f'page_no=187, source_line={ref}'}],
                                                   dimension=dimension))
                self.assert_unwrapped(result, [ref])
                self.assertEqual(self.verified(result)[0]['assertion'], self.sources[ref]['excerpt'])

    def test_only_skill_defined_scope_unwraps(self):  # P1-1
        wrapped = f'page_no=187, source_line={RECEIPT}'
        for delivery in (None, self.make_delivery(scope=False)):
            with self.subTest(delivery=type(delivery).__name__):
                result = self.run_gate(self.report([{'source_ref': wrapped}]), delivery)
                self.assertNotIn('source_ref_unwrapped', result.get('audit', {}).get('warnings', []))
                self.assertEqual(self.verified(result), [])
                self.assertIn(wrapped, [r.get('source_ref') for r in result['audit']['rejections']])

    def test_warning_is_silent_for_readers(self):  # 17 (backend half)
        self.assertTrue(silent_warning('source_ref_unwrapped', ['source_ref_unwrapped']))


if __name__ == '__main__':
    unittest.main()
