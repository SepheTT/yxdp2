"""Writing-only transport binding and local receipt failure contracts.

All material is synthetic. Real request construction, support validation and
saved-result readers run against the existing transport/DB boundary fixtures.
"""
from tests.support import test_env  # noqa: F401

from copy import deepcopy
import json
import unittest
from unittest.mock import Mock, patch

import httpx

from app.services import author_result_service as author
from app.services import patient_record_result_contract as contract
from app.services.check_result_completion import record_writing_parts
from app.services.material_blocks import record_writing as writing
from app.services.source_qa_contract import digest
from app.services.tool_loop_budget import ToolLoopBudgetExceeded
from tests.unit.test_record_writing import (
    engine, original, prose, record_resolver, supported,
)
from tests.unit.test_record_writing_support_details import (
    claims, detailed_response, install_detailed_model, snapshot,
)
from tests.unit.test_record_writing_projection import report as legacy_report, version as legacy_version


BINDING_VERSION = 'writing-host-transport/v1'


def two_batches():
    e = engine([original('甲项已执行。乙项未执行。')])
    prose(e, '活动背景\n甲项已执行。[S1]\n乙项未执行。[S1]')
    return e


def content_model(e, bad_content, *, bad_call=1):
    """Use the existing detailed response fixture around one bad receipt."""
    def model(messages, tools, **kwargs):
        e.budget.input_sent(messages)
        payload = json.loads(messages[1]['content'])
        raw = supported(messages)
        raw['support_details'] = detailed_response(payload)
        content = bad_content(raw, payload) if e.call_model.call_count == bad_call else writing.encoded(raw)
        return dict(content=content, finish_reason='stop')
    e.call_model = Mock(side_effect=model)


def projected_claims(saved, version):
    _, _, parts, _ = record_writing_parts(saved, version)
    return [c for part in parts for c in part['claims']]


def without_transport_markers(saved):
    """Reconstruct the former A2 saved shape without changing its evidence."""
    old = deepcopy(saved)
    def remove(value):
        if isinstance(value, dict):
            value.pop('review_binding_version', None)
            value.pop('host_transport_binding', None)
            for item in value.values():
                remove(item)
        elif isinstance(value, list):
            for item in value:
                remove(item)
    remove(old)
    return old


class WritingTransportBindingTests(unittest.TestCase):
    def test_hash_echo_faults_are_diagnostic_for_three_object_types(self):
        examples = ('用药记录为暂缓执行。', '收费记录为尚未退费。', '检验记录为尚未送检。')
        faults = ('evidence_short_four', 'candidate_short_four', 'evidence_wrong', 'candidate_wrong',
            'evidence_missing', 'candidate_missing', 'both_missing', 'evidence_type', 'candidate_type')
        for text in examples:
            for fault in faults:
                with self.subTest(subject=text[:2], fault=fault):
                    e = engine([original(text)])
                    prose(e, '活动背景\n' + text + '[S1]')
                    returned = []
                    def change(raw, payload):
                        if fault.endswith('short_four'):
                            key = fault.split('_')[0] + '_hash'
                            raw[key] = raw[key][:-4]
                        elif fault == 'evidence_wrong':
                            raw['evidence_hash'] = 'sha256:' + '0' * 64
                        elif fault == 'candidate_wrong':
                            raw['candidate_hash'] = 'sha256:' + '0' * 64
                        elif fault.endswith('_type'):
                            raw[fault.split('_')[0] + '_hash'] = []
                        else:
                            for key in ('candidate_hash', 'evidence_hash'):
                                if fault == 'both_missing' or fault.startswith(key.split('_')[0]):
                                    raw.pop(key)
                        returned.append(deepcopy(raw))
                    install_detailed_model(e, change)
                    with record_resolver(e):
                        e.review_prose()
                    segment, batch = claims(e)[0], e.review['batches'][0]
                    self.assertEqual(segment['status'], 'verified')
                    self.assertTrue(segment['review_receipt']['protocol_validated'])
                    self.assertEqual(batch['review_core_input']['candidate_hash'], batch['candidate_hash'])
                    self.assertEqual(batch['review_core_input']['evidence_hash'], batch['evidence_hash'])
                    self.assertEqual(batch['review']['evidence_hash'], batch['model_evidence_hash'])
                    self.assertEqual(batch['raw_review'], returned[0])
                    self.assertEqual(batch['review_binding_version'], BINDING_VERSION)
                    self.assertEqual(segment['review_receipt']['review_binding_version'], BINDING_VERSION)
                    binding_hash = 'sha256:' + digest(dict(candidate=batch['candidate'],
                        evidence=batch['model_evidence'], evidence_hash=batch['evidence_hash']))
                    self.assertEqual(batch['host_transport_binding'], dict(version=BINDING_VERSION,
                        request_binding_hash=binding_hash, sent_binding_hash=binding_hash))
                    self.assertEqual(e.call_model.call_count, 1)
                    saved = snapshot(e)
                    self.assertEqual(saved['record_writing']['review_binding_version'], BINDING_VERSION)
                    before = deepcopy(saved)
                    self.assertEqual(projected_claims(saved, e.version)[0]['projection_status'], 'verified')
                    self.assertEqual(saved, before)

    def test_bad_content_only_leaves_middle_batch_unreviewed_and_continues(self):
        def bad_header(raw, payload):
            raw['answer_support'] = 'invented'
            return writing.encoded(raw)
        def missing_header(raw, payload):
            raw.pop('support_assessment')
            return writing.encoded(raw)
        def missing_rows(raw, payload):
            raw['segment_reviews'] = []
            return writing.encoded(raw)
        def wrong_rows_type(raw, payload):
            raw['segment_reviews'] = None
            return writing.encoded(raw)
        def duplicate_key(raw, payload):
            return writing.encoded(raw)[:-1] + ',"answer_support":"direct"}'
        def bad_header_type(raw, payload):
            raw['support_assessment'] = []
            return writing.encoded(raw)
        def absent_rows(raw, payload):
            raw.pop('segment_reviews')
            return writing.encoded(raw)
        def extra_field(raw, payload):
            raw['unexpected_field'] = 'extra'
            return writing.encoded(raw)
        faults = dict(bad_json=lambda raw, payload: 'not a JSON review',
            non_object=lambda raw, payload: '[]', bad_header=bad_header,
            missing_header=missing_header, missing_rows=missing_rows,
            wrong_rows_type=wrong_rows_type, duplicate_key=duplicate_key,
            bad_header_type=bad_header_type, absent_rows=absent_rows, extra_field=extra_field,
            null_content=lambda raw, payload: None, boolean_top=lambda raw, payload: 'true',
            null_top=lambda raw, payload: 'null')
        for fault, content in faults.items():
            with self.subTest(fault=fault):
                e = engine([original('甲项已执行。乙项未执行。丙项待安排。')])
                prose(e, '活动背景\n甲项已执行。[S1]\n乙项未执行。[S1]\n丙项待安排。[S1]')
                frozen = deepcopy(e.segments)
                content_model(e, content, bad_call=2)
                with record_resolver(e), patch(
                        'app.services.document_source_limited_explanation_service.MAX_SEGMENTS', 1):
                    e.review_prose()
                self.assertEqual([s['status'] for s in claims(e)], ['verified', 'unreviewed', 'verified'])
                self.assertIsNone(claims(e)[1]['review_receipt'])
                self.assertTrue(claims(e)[1]['diagnostics'])
                self.assertTrue(claims(e)[0]['review_receipt']['protocol_validated'])
                self.assertTrue(claims(e)[2]['review_receipt']['protocol_validated'])
                self.assertEqual(e.call_model.call_count, 3)
                self.assertEqual(len(e.review['batches']), 3)
                self.assertEqual([b['status'] for b in e.review['batches']], ['completed', 'failed', 'completed'])
                self.assertNotIn('review_hash', e.review['batches'][1])
                self.assertTrue(e.save.called)
                self.assertEqual([(s['text'], s['start'], s['end'], s['evidence_refs']) for s in e.segments],
                    [(s['text'], s['start'], s['end'], s['evidence_refs']) for s in frozen])
                saved = snapshot(e)
                self.assertEqual(saved['analysis_completion'], 'incomplete')
                self.assertFalse(saved['record_writing']['completed'])
                self.assertEqual([c['projection_status'] for c in projected_claims(saved, e.version)],
                    ['verified', 'unreviewed', 'verified'])
                view = author.project_record_writing(e.version, saved)
                self.assertIn('甲项已执行。', view['sections']['context'])
                self.assertIn('乙项未执行。', view['sections']['context'])
                self.assertIn('丙项待安排。', view['sections']['context'])
                self.assertEqual(view['sections']['context'].count('（本句尚未核实）'), 1)

    def test_wrong_duplicate_out_of_range_and_out_of_order_ids_remain_fatal(self):
        faults = ('foreign', 'duplicate', 'out_of_order', 'extra_id',
            'missing_header_and_foreign', 'bad_header_and_duplicate', 'short_rows_and_foreign')
        for fault in faults:
            with self.subTest(fault=fault):
                e = engine([original('甲项已执行。乙项未执行。丙项待安排。')])
                prose(e, '活动背景\n甲项已执行。[S1]\n乙项未执行。[S1]\n丙项待安排。[S1]')
                def change(raw, payload):
                    if e.call_model.call_count != 1:
                        return
                    rows = raw['segment_reviews']
                    if fault == 'out_of_order':
                        rows.reverse()
                    elif fault in ('duplicate', 'bad_header_and_duplicate'):
                        rows[1]['segment_id'] = rows[0]['segment_id']
                    elif fault == 'extra_id':
                        rows.append(dict(segment_id='segment-3', verdict='supported', evidence_refs=['S1']))
                    else:
                        rows[0]['segment_id'] = 'foreign-segment'
                    if fault == 'missing_header_and_foreign':
                        raw.pop('support_assessment')
                    if fault == 'bad_header_and_duplicate':
                        raw['answer_support'] = 'invented'
                    if fault == 'short_rows_and_foreign':
                        raw['segment_reviews'] = rows[:1]
                install_detailed_model(e, change)
                with record_resolver(e), patch(
                        'app.services.document_source_limited_explanation_service.MAX_SEGMENTS', 2), \
                        self.assertRaises(ValueError):
                    e.review_prose()
                self.assertEqual(e.call_model.call_count, 1)
                self.assertTrue(all(s['status'] == 'unreviewed' for s in claims(e)))
                self.assertTrue(all(s['review_receipt'] is None for s in claims(e)))
                self.assertEqual(len(e.review['batches']), 1)

    def test_call_layer_errors_are_not_reclassified_as_bad_model_content(self):
        for exc in (ValueError('http_outer_json_invalid'), RuntimeError('http_protocol_invalid'),
                TimeoutError('transport_timeout'), httpx.ReadTimeout('transport_timeout')):
            with self.subTest(error=type(exc).__name__):
                e = two_batches()
                def model(messages, tools, **kwargs):
                    e.budget.input_sent(messages)
                    raise exc
                e.call_model = Mock(side_effect=model)
                with record_resolver(e), patch(
                        'app.services.document_source_limited_explanation_service.MAX_SEGMENTS', 1), \
                        self.assertRaises(type(exc)) as caught:
                    e.review_prose()
                self.assertIs(caught.exception, exc)
                self.assertEqual(e.call_model.call_count, 1)
                self.assertTrue(all(s['status'] == 'unreviewed' and s['review_receipt'] is None
                    for s in claims(e)))

    def test_budget_cancel_time_and_truncation_remain_fatal(self):
        for fault in ('cancel', 'time', 'budget', 'truncation'):
            with self.subTest(fault=fault):
                e = two_batches()
                def model(messages, tools, **kwargs):
                    e.budget.input_sent(messages)
                    if fault == 'budget':
                        raise ToolLoopBudgetExceeded('cumulative_input_cap')
                    return dict(content='not a JSON review', finish_reason='length')
                e.call_model = Mock(side_effect=model)
                if fault == 'cancel':
                    e.cancelled = lambda: True
                elif fault == 'time':
                    e.budget.max_seconds = .001
                with record_resolver(e), patch(
                        'app.services.document_source_limited_explanation_service.MAX_SEGMENTS', 1), \
                        self.assertRaises(ToolLoopBudgetExceeded):
                    e.review_prose()
                self.assertEqual(e.call_model.call_count, 0 if fault in ('cancel', 'time') else 1)
                self.assertTrue(all(s['status'] == 'unreviewed' and s['review_receipt'] is None
                    for s in claims(e)))

    def test_no_actual_send_and_changed_sent_body_remain_fatal(self):
        for fault in ('unsent', 'changed_body'):
            with self.subTest(fault=fault):
                e = two_batches()
                def model(messages, tools, **kwargs):
                    if fault == 'changed_body':
                        changed = deepcopy(messages)
                        payload = json.loads(changed[1]['content'])
                        payload['question'] += 'changed'
                        changed[1]['content'] = writing.encoded(payload)
                        e.budget.input_sent(changed)
                    return dict(content='not a JSON review', finish_reason='stop')
                e.call_model = Mock(side_effect=model)
                with record_resolver(e), patch(
                        'app.services.document_source_limited_explanation_service.MAX_SEGMENTS', 1), \
                        self.assertRaisesRegex(ValueError, 'not_actually_sent|binding|body'):
                    e.review_prose()
                self.assertEqual(e.call_model.call_count, 1)
                self.assertTrue(all(s['review_receipt'] is None for s in claims(e)))

    def test_source_changes_win_over_a_recoverable_bad_content_receipt(self):
        for fault in ('resolver', 'host_mapping'):
            with self.subTest(fault=fault):
                e = two_batches()
                def model(messages, tools, **kwargs):
                    e.budget.input_sent(messages)
                    return dict(content='not a JSON review', finish_reason='stop')
                e.call_model = Mock(side_effect=model)
                def resolve(conn, run_id, claim, **kwargs):
                    source = dict(e.originals[0]['source'], excerpt=e.originals[0]['text'])
                    if fault == 'resolver' and e.call_model.called:
                        source['excerpt'] = '变更后的来源。'
                    elif fault == 'host_mapping' and e.call_model.called:
                        source['locator'] = dict(detail_id='changed-host-locator')
                    return source, None
                with patch.object(contract, '_record_ref', side_effect=resolve), patch(
                        'app.services.document_source_limited_explanation_service.MAX_SEGMENTS', 1), \
                        self.assertRaisesRegex(ValueError, 'source|evidence_changed'):
                    e.review_prose()
                self.assertEqual(e.call_model.call_count, 1)
                self.assertTrue(all(s['review_receipt'] is None for s in claims(e)))

    def test_hash_tolerance_does_not_relax_own_refs_quote_or_a2_coverage(self):
        for fault in ('own_ref', 'quote', 'cross_unit', 'coverage', 'missing_details'):
            with self.subTest(fault=fault):
                e = engine([original('甲项已执行。', 'u1', 'r1'), original('乙项未执行。', 'u2', 'r2')])
                prose(e, '活动背景\n甲项已执行。[S1]\n乙项未执行。[S2]')
                def change(raw, payload):
                    raw['evidence_hash'] = raw['evidence_hash'][:-4]
                    row = raw['support_details'][0]['assertions'][0]
                    if fault == 'own_ref':
                        row['supports'] = [dict(ref='S2', quote='乙项未执行。')]
                    elif fault == 'quote':
                        row['supports'][0]['quote'] = '甲项执行完毕。'
                    elif fault == 'cross_unit':
                        row['supports'][0]['quote'] = '甲项已执行。乙项未执行。'
                    elif fault == 'missing_details':
                        raw.pop('support_details')
                    else:
                        row['text'] = '甲项。'
                install_detailed_model(e, change)
                with record_resolver(e):
                    e.review_prose()
                self.assertEqual([s['status'] for s in claims(e)],
                    ['unreviewed', 'unreviewed' if fault == 'missing_details' else 'verified'])
                saved = snapshot(e)
                self.assertEqual([c['projection_status'] for c in projected_claims(saved, e.version)],
                    ['unreviewed', 'unreviewed' if fault == 'missing_details' else 'verified'])

    def test_sent_binding_and_pending_pair_tampering_remain_fatal_even_with_bad_content(self):
        for fault in ('sent_hash', 'request_hash', 'version', 'pending_pair'):
            with self.subTest(fault=fault):
                e = two_batches()
                def model(messages, tools, **kwargs):
                    e.budget.input_sent(messages)
                    binding = e.pending_review['receipt']['host_transport_binding']
                    if fault == 'pending_pair':
                        e.pending_review = None
                    elif fault == 'version':
                        binding['version'] = 'writing-host-transport/unknown'
                    else:
                        binding['sent_binding_hash' if fault == 'sent_hash' else 'request_binding_hash'] = 'sha256:bad'
                    return dict(content='not a JSON review', finish_reason='stop')
                e.call_model = Mock(side_effect=model)
                with record_resolver(e), patch(
                        'app.services.document_source_limited_explanation_service.MAX_SEGMENTS', 1), \
                        self.assertRaisesRegex(ValueError, 'binding|pending'):
                    e.review_prose()
                self.assertEqual(e.call_model.call_count, 1)
                self.assertTrue(all(s['review_receipt'] is None for s in claims(e)))

    def test_new_saved_binding_or_evidence_tampering_never_restores_credit(self):
        e = engine([original('甲项已执行。')])
        prose(e, '活动背景\n甲项已执行。[S1]')
        install_detailed_model(e)
        with record_resolver(e):
            e.review_prose()
        saved = snapshot(e)
        self.assertEqual(saved['record_writing']['review_binding_version'], BINDING_VERSION)
        self.assertEqual(projected_claims(saved, e.version)[0]['projection_status'], 'verified')
        faults = ('top_missing', 'batch_missing', 'receipt_missing', 'top_unknown', 'batch_unknown',
            'receipt_unknown', 'binding_missing', 'binding_version', 'request_hash', 'sent_hash',
            'sent_false', 'candidate', 'evidence', 'mapping', 'details', 'core', 'review_hash',
            'local_global_id', 'offset')
        for fault in faults:
            with self.subTest(fault=fault):
                bad = deepcopy(saved)
                host = bad['record_writing']
                batch = host['review']['batches'][0]
                segment = next(s for s in host['segments'] if s['kind'] == 'claim')
                receipt = segment['review_receipt']
                if fault.split('_')[0] in ('top', 'batch', 'receipt'):
                    target = dict(top=host, batch=batch, receipt=receipt)[fault.split('_')[0]]
                    if fault.endswith('missing'):
                        target.pop('review_binding_version')
                    else:
                        target['review_binding_version'] = 'writing-host-transport/unknown'
                elif fault == 'binding_missing':
                    batch.pop('host_transport_binding')
                elif fault == 'binding_version':
                    batch['host_transport_binding']['version'] = 'writing-host-transport/unknown'
                elif fault in ('request_hash', 'sent_hash'):
                    batch['host_transport_binding'][fault.replace('_hash', '_binding_hash')] = 'sha256:bad'
                elif fault == 'sent_false':
                    batch['sent'] = False
                elif fault == 'candidate':
                    batch['candidate']['segments'][0]['text'] = '改写后的候选。'
                elif fault == 'evidence':
                    batch['model_evidence'][0]['text'] = '替换后的模型原文。'
                elif fault == 'mapping':
                    batch['host_source_mapping']['S1']['source']['locator'] = dict(detail_id='changed')
                elif fault == 'details':
                    batch['support_details'][0]['assertions'][0]['text'] = '甲项。'
                elif fault == 'core':
                    batch['review_core_input']['segment_reviews'][0]['verdict'] = 'unknown'
                elif fault == 'review_hash':
                    batch['review_hash'] = 'sha256:bad'
                elif fault == 'local_global_id':
                    batch['local_to_global'][receipt['local_segment_id']] = 'foreign-global-id'
                else:
                    batch['offsets'][segment['segment_id']]['start'] += 1
                before = deepcopy(bad)
                self.assertEqual(projected_claims(bad, e.version)[0]['projection_status'], 'unreviewed')
                view = author.project_record_writing(e.version, bad)
                self.assertIn('甲项已执行。', view['sections']['context'])
                self.assertIn('（本句尚未核实）', view['sections']['context'])
                self.assertEqual(bad, before)

    def test_partial_transport_markers_cannot_enter_the_legacy_reader(self):
        for fault in ('top', 'batch', 'receipt', 'binding_only'):
            with self.subTest(fault=fault):
                saved = legacy_report()
                host = saved['record_writing']
                batch = host['review']['batches'][0]
                segment = next(s for s in host['segments'] if s['kind'] == 'claim')
                if fault == 'binding_only':
                    batch['host_transport_binding'] = dict(version=BINDING_VERSION,
                        request_binding_hash='sha256:bad', sent_binding_hash='sha256:bad')
                else:
                    target = dict(top=host, batch=batch, receipt=segment['review_receipt'])[fault]
                    target['review_binding_version'] = BINDING_VERSION
                before = deepcopy(saved)
                self.assertEqual(projected_claims(saved, legacy_version())[0]['projection_status'], 'unreviewed')
                self.assertEqual(saved, before)

    def test_old_a2_keeps_strict_echo_and_failed_receipts_stay_unreviewed(self):
        e = engine([original('甲项已执行。')])
        prose(e, '活动背景\n甲项已执行。[S1]')
        install_detailed_model(e)
        with record_resolver(e):
            e.review_prose()
        old = without_transport_markers(snapshot(e))
        before = deepcopy(old)
        self.assertEqual(projected_claims(old, e.version)[0]['projection_status'], 'verified')
        self.assertEqual(old, before)
        for fault in ('candidate_hash', 'evidence_hash', 'failed'):
            with self.subTest(fault=fault):
                bad = deepcopy(old)
                host = bad['record_writing']
                if fault == 'failed':
                    host['review']['batches'][0]['status'] = 'failed'
                    segment = next(s for s in host['segments'] if s['kind'] == 'claim')
                    segment.update(status='unreviewed', review_receipt=None)
                else:
                    host['review']['batches'][0]['raw_review'][fault] = 'sha256:bad'
                frozen = deepcopy(bad)
                self.assertEqual(projected_claims(bad, e.version)[0]['projection_status'], 'unreviewed')
                self.assertEqual(bad, frozen)
        legacy = legacy_report()
        frozen = deepcopy(legacy)
        self.assertTrue(all(c['projection_status'] == 'verified'
            for c in projected_claims(legacy, legacy_version())))
        self.assertEqual(legacy, frozen)

    def test_writing_prompt_retires_echo_without_relaxing_shared_validator(self):
        from app.services import document_source_limited_explanation_service as shared
        e = engine([original('甲项已执行。')])
        prose(e, '活动背景\n甲项已执行。[S1]')
        with record_resolver(e):
            candidate, _, evidence, messages = e.review_request(claims(e))
        self.assertNotIn('字段candidate_hash/evidence_hash原样回传', messages[0]['content'])
        self.assertIn('无需', messages[0]['content'])
        raw = supported(messages)
        raw.pop('diagnostics')
        raw['candidate_hash'] = 'sha256:bad'
        with self.assertRaises(ValueError):
            shared._validated_review(candidate, raw, workset_refs={u['citation'] for u in evidence},
                answer_support_boundary=True)


if __name__ == '__main__':
    unittest.main()
