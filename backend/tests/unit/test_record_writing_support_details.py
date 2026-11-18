"""Writing-only support receipts: real validators, no model/DB/network calls.

Private W1 acceptance cases read the sealed R7 fixture locally; the synthetic
contract cases are always runnable and never depend on that private directory.
"""
from tests.support import test_env  # noqa: F401

from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from app.services import author_result_service as author
from app.services.check_result_completion import record_writing_parts
from app.services.material_blocks import record_writing as writing
from app.services.patient_record_sourceqa_enhanced import writing_review_messages
from app.services.source_qa_contract import digest
from tests.unit.test_record_writing import (
    engine, fake_model, original, prose, record_resolver, supported,
)
from tests.unit.test_record_writing_projection import (
    claim as saved_claim, report as legacy_report, version as saved_version,
)


SUPPORT_VERSION = 'writing-support-details/v1'
R7_ROOT = Path(os.environ.get('YAOLI_R7_FROZEN_ROOT',
    str(Path.home() / '.yxdp2/ops/yaoli-20261117/redesign7/private/W1-sections')))
R7_READBACK_SHA256 = 'ab1286c8adef101d6691c3832845158cc6663c61746da5a5114713e62f297619'


def claims(e):
    return [s for s in e.segments if s['kind'] == 'claim']


def detail(text, supports, *, verdict='supported', reason=None, inference=None):
    row = dict(text=text, verdict=verdict, supports=deepcopy(supports))
    if reason is not None:
        row['reason'] = reason
    if inference is not None:
        row['inference'] = deepcopy(inference)
    return row


def detailed_response(payload):
    """A transport fixture, not an independent semantic assessment."""
    by_ref = {e['citation']: e for e in payload['evidence']}
    rows = []
    for s in payload['candidate']['segments']:
        quotes = [dict(ref=r, quote=by_ref[r]['text']) for r in s['evidence_unit_refs']]
        rows.append(dict(segment_id=s['segment_id'], assertions=[detail(s['text'], quotes)]))
    return rows


def install_detailed_model(e, change=None):
    def model(messages, tools, **kwargs):
        e.budget.input_sent(messages)
        payload = json.loads(messages[1]['content'])
        raw = supported(messages)
        raw['support_details'] = detailed_response(payload)
        if change is not None:
            change(raw, payload)
        return dict(content=writing.encoded(raw), finish_reason='stop')
    e.call_model = Mock(side_effect=model)


def reviewed(materials, body, change=None):
    e = engine(materials)
    prose(e, '活动背景\n' + body)
    install_detailed_model(e, change)
    with record_resolver(e):
        e.review_prose()
    return e


def snapshot(e):
    with patch('app.services.material_blocks.transaction.validate_report', return_value=dict(
            output_object=dict(gaps=[]), output='', audit=dict(rejections=[]), warnings=[])):
        return json.loads(writing.encoded(e.validate()['output_object']))


class WritingSupportDetailTests(unittest.TestCase):
    def test_supported_without_details_cannot_earn_credit(self):
        e = engine([original('执行记录为甲项。')])
        prose(e, '活动背景\n执行记录为甲项。[S1]')
        fake_model(e)  # The exact pre-A2 response is deliberately insufficient.
        with record_resolver(e):
            e.review_prose()
        self.assertEqual(claims(e)[0]['status'], 'unreviewed')
        batch = e.review['batches'][0]
        self.assertEqual(batch['raw_review']['segment_reviews'][0]['verdict'], 'supported')
        self.assertEqual(batch['review']['segment_reviews'][0]['verdict'], 'unknown')
        self.assertTrue(batch['rejected_rows'])
        self.assertNotEqual(batch['review_hash'], '')

    def test_complete_own_quote_and_full_proposition_are_accepted(self):
        e = reviewed([original('甲项已执行，乙项未执行。')],
            '甲项已执行，乙项未执行。[S1]')
        segment = claims(e)[0]
        self.assertEqual(segment['status'], 'verified')
        self.assertEqual(segment['review_receipt']['verdict'], 'supported')
        self.assertEqual(e.prose[segment['start']:segment['end']], segment['text'])
        batch = e.review['batches'][0]
        self.assertEqual(set(batch['host_review_input']['segment_reviews'][0]),
            {'segment_id', 'verdict', 'evidence_refs'})
        self.assertNotIn('support_details', batch['host_review_input'])
        self.assertEqual(batch['support_contract_version'], SUPPORT_VERSION)
        self.assertEqual(batch['support_details_hash'], 'sha256:' + digest(batch['support_details']))
        self.assertEqual(batch['model_evidence_hash'], batch['evidence_hash'])
        self.assertEqual(batch['model_evidence_hash'], 'sha256:' + digest(batch['model_evidence']))
        self.assertEqual(batch['host_source_mapping_hash'], 'sha256:' + digest(batch['host_source_mapping']))
        self.assertEqual(batch['host_source_mapping']['S1']['source']['excerpt'], e.originals[0]['text'])

    def test_omitted_tail_negation_and_relationship_symbols_are_not_normalized_away(self):
        examples = [
            ('已执行甲项，目的仍待核实。[S1]', '已执行甲项，'),
            ('乙项未执行。[S1]', '乙项执行。'),
            ('差值为-2，阈值>1。[S1]', '差值为2，阈值1。'),
        ]
        for text, incomplete in examples:
            with self.subTest(case=examples.index((text, incomplete))):
                def change(raw, payload):
                    raw['support_details'][0]['assertions'][0]['text'] = incomplete
                e = reviewed([original(text.replace('[S1]', ''))], text, change)
                self.assertEqual(claims(e)[0]['status'], 'unreviewed')
                self.assertEqual(claims(e)[0]['text'], text)
                self.assertEqual(e.review['batches'][0]['raw_review']['segment_reviews'][0]['verdict'], 'supported')
                self.assertEqual(e.review['batches'][0]['review']['segment_reviews'][0]['verdict'], 'unknown')

    def test_complete_clauses_may_partition_but_word_fragments_do_not(self):
        body = '甲项已执行，乙项未执行。[S1]'
        for fragments, expected in [
                (['甲项已执行，', '乙项未执行。'], 'verified'),
                (['甲项', '已', '执行', '，', '乙项', '未', '执行', '。'], 'unreviewed'),
                (['乙项未执行。', '甲项已执行，'], 'unreviewed')]:
            with self.subTest(fragment_count=len(fragments), expected=expected):
                def change(raw, payload):
                    supports = raw['support_details'][0]['assertions'][0]['supports']
                    raw['support_details'][0]['assertions'] = [detail(t, supports) for t in fragments]
                e = reviewed([original('甲项已执行，乙项未执行。')], body, change)
                self.assertEqual(claims(e)[0]['status'], expected)

    def test_only_real_markdown_boundaries_and_citation_whitespace_are_ignorable(self):
        def change(raw, payload):
            raw['support_details'][0]['assertions'][0]['text'] = '甲项已执行。'
        e = reviewed([original('甲项已执行。')], '- **甲项已执行**。 [S1]', change)
        self.assertEqual(claims(e)[0]['status'], 'verified')

    def test_real_quote_with_non_supported_assertion_keeps_original_and_is_flagged(self):
        def change(raw, payload):
            item = raw['support_details'][0]['assertions'][0]
            item.update(verdict='unsupported', reason='原文只有执行状态，没有说明执行目的。')
        text = '甲项已执行以改善乙状态。[S1]'
        e = reviewed([original('甲项已执行。')], text, change)
        segment = claims(e)[0]
        self.assertEqual(segment['status'], 'flagged')
        self.assertNotEqual(segment['review_receipt']['verdict'], 'supported')
        self.assertEqual(segment['text'], text)
        self.assertTrue(any(d['code'] == 'support_unestablished' for d in segment['diagnostics']))
        output = author.project_record_writing(e.version, snapshot(e))
        self.assertIn('甲项已执行以改善乙状态。', output['sections']['context'])
        self.assertIn('（待核：', output['sections']['context'])
        self.assertNotIn('未作为有效正文展示', output['sections']['context'])

    def test_original_non_supported_core_cannot_be_promoted_by_supported_details(self):
        for verdict in ('unsupported', 'conflict', 'unknown'):
            with self.subTest(verdict=verdict):
                def change(raw, payload):
                    raw.update(support_assessment='partial', answer_support='partial', task_completeness='partial')
                    raw['segment_reviews'][0]['verdict'] = verdict
                    raw['diagnostics'] = [dict(segment_id='segment-1', code='support_unestablished',
                        message='原复核没有认定全部论断获支持。')]
                e = reviewed([original('甲项已执行。')], '甲项已执行。[S1]', change)
                self.assertEqual(claims(e)[0]['status'], 'flagged')
                self.assertEqual(claims(e)[0]['review_receipt']['verdict'], verdict)

    def test_neighbor_ref_cross_unit_splice_and_invented_quote_never_grant_credit(self):
        materials = [original('甲项已执行。', 'u1', 'r1'), original('乙项未执行。', 'u2', 'r2')]
        for fault in ('neighbor_ref', 'cross_unit', 'invented'):
            with self.subTest(fault=fault):
                def change(raw, payload):
                    target = raw['support_details'][0]['assertions'][0]
                    target['supports'] = [dict(ref='S2', quote='乙项未执行。')] if fault == 'neighbor_ref' else [
                        dict(ref='S1', quote='甲项已执行。乙项未执行。' if fault == 'cross_unit' else '甲项已确认完成。')]
                e = reviewed(materials, '甲项已执行。[S1]\n乙项未执行。[S2]', change)
                self.assertEqual([s['status'] for s in claims(e)], ['unreviewed', 'verified'])
                self.assertTrue(all(s['status'] != 'blocked' for s in claims(e)))

    def test_quote_must_fit_one_physical_unit_even_inside_a_complete_virtual_source(self):
        from app.services.material_blocks import full_read
        first, second = '甲项已执行。', '乙项未执行。'
        combined = first + '\n' + second
        for cross_boundary in (False, True):
            with self.subTest(cross_boundary=cross_boundary):
                e = engine([original(combined, 'virtual', 'group-ref')])
                e.originals[0]['source']['physical_spans'] = [
                    dict(unit_id='physical-a', start=0, end=len(first), chunk_start=0, chunk_end=len(first)),
                    dict(unit_id='physical-b', start=0, end=len(second),
                        chunk_start=len(first) + 1, chunk_end=len(combined))]
                e.manifest['total_chars'] = len(first) + len(second)
                e.manifest['units'] = [dict(unit_id=uid, chars=len(text), page_no=1,
                    content_version=hashlib.md5(text.encode()).hexdigest())
                    for uid, text in (('physical-a', first), ('physical-b', second))]
                e.coverage = full_read.Coverage(e.manifest)
                e.coverage.observe(e.originals, stage='acquired')
                e.batches = [e.batch(e.originals, set())]
                prose(e, '活动背景\n甲项已执行，乙项未执行。[S1]')
                def change(raw, payload):
                    quotes = [combined] if cross_boundary else [first, second]
                    raw['support_details'][0]['assertions'][0]['supports'] = [
                        dict(ref='S1', quote=q) for q in quotes]
                install_detailed_model(e, change)
                with record_resolver(e):
                    e.review_prose()
                self.assertEqual(claims(e)[0]['status'], 'unreviewed' if cross_boundary else 'verified')

    def test_bad_details_or_bad_core_row_only_reject_the_identifiable_original_slot(self):
        for fault in ('null_details', 'null_row', 'null_assertions', 'invalid_verdict', 'core_row'):
            with self.subTest(fault=fault):
                def change(raw, payload):
                    if fault == 'null_details':
                        raw['support_details'] = None
                    elif fault == 'null_row':
                        raw['support_details'][0] = None
                    elif fault == 'null_assertions':
                        raw['support_details'][0]['assertions'] = None
                    elif fault == 'invalid_verdict':
                        raw['support_details'][0]['assertions'][0]['verdict'] = 'almost-supported'
                    else:
                        raw['segment_reviews'][0]['verdict'] = 'almost-supported'
                e = reviewed([original('甲项已执行。', 'u1', 'r1'), original('乙项未执行。', 'u2', 'r2')],
                    '甲项已执行。[S1]\n乙项未执行。[S2]', change)
                self.assertEqual(claims(e)[0]['status'], 'unreviewed')
                self.assertEqual(claims(e)[1]['status'], 'unreviewed' if fault == 'null_details' else 'verified')
                self.assertEqual(e.review['batches'][0]['status'], 'completed')

    def test_finite_inference_with_own_premises_and_boundary_remains_acceptable(self):
        def change(raw, payload):
            raw['support_details'][0]['assertions'][0]['inference'] = dict(
                premises='两次记录分别明确为未执行和已执行。', boundary='只推断两次记录间状态改变，不推断具体执行时刻。')
        e = reviewed([original('首次记录甲项未执行；复查记录甲项已执行。')],
            '甲项状态在两次记录之间发生改变，具体执行时刻尚不明确。[S1]', change)
        self.assertEqual(claims(e)[0]['status'], 'verified')

    def test_inference_declaration_requires_both_premises_and_boundary(self):
        for missing in ('premises', 'boundary'):
            with self.subTest(missing=missing):
                def change(raw, payload):
                    value = dict(premises='前提原文。', boundary='限定边界。')
                    value.pop(missing)
                    raw['support_details'][0]['assertions'][0]['inference'] = value
                e = reviewed([original('甲项已执行。')], '甲项已执行。[S1]', change)
                self.assertEqual(claims(e)[0]['status'], 'unreviewed')

    def test_three_object_paths_accept_faithful_text_and_flag_semantic_gap(self):
        pairs = [
            ('用药', '甲药已执行；未说明给药目的。', '甲药已执行。', '甲药已执行用于改善乙状态。'),
            ('用药时序', '2026-11-16甲药未执行；2026-11-17甲药已执行。',
                '2026-11-16甲药未执行，2026-11-17甲药已执行。',
                '2026-11-16甲药已执行，2026-11-17甲药未执行。'),
            ('收费', '项目金额12元；状态为申请退费。', '项目金额12元，正在申请退费。', '项目金额12元，已经退费。'),
            ('收费明示状态', '项目金额12元；状态为已退费。', '项目金额12元，已经退费。',
                '项目金额12元，符合报销。'),
            ('检验', '复查值为4mmol/L；未给出诊断。', '复查值为4mmol/L。', '首次值为4mmol/L，已确诊乙状态。'),
            ('检验明示诊断', '复查值为4mmol/L；对应诊断记为乙状态。',
                '复查值为4mmol/L，对应诊断记为乙状态。', '首次值为4mmol/L，对应诊断记为乙状态。'),
        ]
        for subject, source, faithful, unsupported in pairs:
            with self.subTest(subject=subject):
                def change(raw, payload):
                    raw['support_details'][1]['assertions'][0].update(verdict='unsupported',
                        reason='自身引用没有支持新增的归因、状态或时点关系。')
                e = reviewed([original(source)], faithful + '[S1]\n' + unsupported + '[S1]', change)
                self.assertEqual([s['status'] for s in claims(e)], ['verified', 'flagged'])

    def test_no_ref_and_zero_hit_without_proof_do_not_prove_absence(self):
        e = engine([original('甲项登记在案。')])
        prose(e, '活动背景\n没有乙项记录。')
        install_detailed_model(e)
        with record_resolver(e):
            e.review_prose()
        self.assertEqual(claims(e)[0]['status'], 'unreviewed')
        e.call_model.assert_not_called()
        def change(raw, payload):
            raw['support_details'][0]['assertions'][0].update(verdict='unknown',
                reason='只有关键词零命中，没有针对完整范围的有效查缺回执。')
        e = reviewed([original('关键词检索：零命中。')], '原文没有乙项记录。[S1]', change)
        self.assertEqual(claims(e)[0]['status'], 'flagged')
        self.assertFalse(e.checks)

    def test_new_snapshot_declares_contract_and_readback_rechecks_details(self):
        e = reviewed([original('甲项已执行。')], '甲项已执行。[S1]')
        saved = snapshot(e)
        self.assertEqual(saved['record_writing']['support_contract_version'], SUPPORT_VERSION)
        for fault in ('missing', 'changed', 'stale_core', 'wrong_model_view', 'wrong_host_mapping'):
            with self.subTest(fault=fault):
                bad = deepcopy(saved)
                batch = bad['record_writing']['review']['batches'][0]
                if fault == 'missing':
                    batch.pop('support_details', None)
                elif fault == 'changed':
                    batch['support_details'][0]['assertions'][0]['text'] = '甲项。'
                elif fault == 'stale_core':
                    batch['host_review_input']['segment_reviews'][0]['verdict'] = 'unknown'
                elif fault == 'wrong_model_view':
                    batch['model_evidence'][0]['text'] = '被替换的原文。'
                else:
                    batch['host_source_mapping']['S1']['source']['excerpt'] = '被替换的宿主原文。'
                _, _, parts, _ = record_writing_parts(bad, e.version)
                target = next(c for part in parts for c in part['claims'])
                self.assertEqual(target['projection_status'], 'unreviewed')
                projected = author.project_record_writing(e.version, bad)
                self.assertIn('甲项已执行。', projected['sections']['context'])
                self.assertIn('（待核：', projected['sections']['context'])

    def test_new_version_cannot_use_legacy_receipt_to_restore_verified(self):
        saved = legacy_report()
        saved['record_writing']['support_contract_version'] = SUPPORT_VERSION
        saved_claim(saved)['status'] = 'verified'
        before = deepcopy(saved)
        _, _, parts, _ = record_writing_parts(saved, saved_version())
        self.assertTrue(all(c['projection_status'] == 'unreviewed' for p in parts for c in p['claims']))
        self.assertEqual(saved, before)

    def test_partial_new_contract_markers_cannot_be_misread_as_a_legacy_run(self):
        for marker in ('receipt', 'batch', 'unknown_version'):
            with self.subTest(marker=marker):
                saved = legacy_report()
                if marker == 'receipt':
                    saved_claim(saved)['review_receipt']['support_contract_version'] = SUPPORT_VERSION
                elif marker == 'batch':
                    saved['record_writing']['review']['batches'][0]['support_contract_version'] = SUPPORT_VERSION
                else:
                    saved['record_writing']['support_contract_version'] = 'writing-support-details/unknown'
                _, _, parts, _ = record_writing_parts(saved, saved_version())
                target = next(c for part in parts for c in part['claims'])
                self.assertEqual(target['projection_status'], 'unreviewed')

    def test_deleting_only_top_level_version_cannot_fall_back_to_legacy_credit(self):
        e = reviewed([original('甲项已执行。')], '甲项已执行。[S1]')
        saved = snapshot(e)
        saved['record_writing'].pop('support_contract_version', None)
        _, _, parts, _ = record_writing_parts(saved, e.version)
        target = next(c for part in parts for c in part['claims'])
        self.assertEqual(target['projection_status'], 'unreviewed')
        projected = author.project_record_writing(e.version, saved)
        self.assertIn('（待核：', projected['sections']['context'])

    def test_old_sealed_snapshot_remains_readable_without_retroactive_details(self):
        saved = legacy_report()
        before = deepcopy(saved)
        _, _, parts, _ = record_writing_parts(saved, saved_version())
        self.assertTrue(all(c['projection_status'] == 'verified' for p in parts for c in p['claims']))
        self.assertEqual(saved, before)


class WritingReviewModelViewTests(unittest.TestCase):
    def test_complete_text_context_and_quality_remain_but_canonical_copy_is_not_sent(self):
        text = '首行完整原文。\n' + '后续内容与否定均保留。' * 300
        canonical = dict(source_ref='host-only-receipt', excerpt=text,
            source_date='2026-11-17T09:00:00', event_time='2026-11-16T18:00:00',
            representation='structured_row', quality='needs_original_check',
            source_role='recorded_order', page_no=7,
            evidence_recognition=dict(status='partial', notices=['局部识别不确定']),
            source_metadata=dict(recorded_time_role='record_time', event_time_role='event_time'),
            structured_row=dict(headers=['对象', '数值', '单位'], cells=['甲', '4', 'mmol/L'],
                footnotes=['复查值'], relation_status='column_relation_uncertain'),
            original_source_url='https://host.invalid/private',
            locator=dict(detail_id='host-only-id'), content_hash='host-only-hash',
            encounter_id='host-only-encounter', version_id='host-only-version')
        sources = dict(S1=dict(source_kind='record', source_ref=canonical['source_ref'],
            text=text, source=deepcopy(canonical)))
        segment = dict(text='甲项原文。[S1]', evidence_refs=['S1'], missing_check_ids=[])
        frozen = deepcopy(sources)
        _, evidence_hash, evidence, messages = writing_review_messages('核对原句', [segment], sources)
        row = evidence[0]
        self.assertEqual(row['text'], text)
        self.assertEqual(row['citation'], 'S1')
        self.assertEqual(row['source_kind'], 'record')
        self.assertNotIn('source', row)
        wire = messages[1]['content']
        self.assertEqual(wire.count('后续内容与否定均保留。'), 300)
        for preserved in ('2026-11-17T09:00:00', '2026-11-16T18:00:00', 'structured_row',
                'needs_original_check', 'recorded_order', 'record_time', 'event_time',
                '局部识别不确定', 'mmol/L', '复查值', 'column_relation_uncertain'):
            self.assertIn(preserved, wire)
        for host_only in ('host-only-id', 'host-only-hash', 'host-only-encounter',
                'host-only-version', 'https://host.invalid/private'):
            self.assertNotIn(host_only, wire)
        self.assertEqual(evidence_hash, 'sha256:' + digest(evidence))
        self.assertEqual(sources, frozen)

    def test_distinct_sources_are_not_merged_even_when_text_is_equal(self):
        text = '两个不同位置恰好有同一句原文。'
        sources = {f'S{i}': dict(source_kind='record', source_ref=f'host-{i}', text=text,
            source=dict(source_ref=f'host-{i}', excerpt=text, source_date=f'2026-11-{i:02d}'))
            for i in (1, 2)}
        segment = dict(text='原句。[S1][S2]', evidence_refs=['S1', 'S2'], missing_check_ids=[])
        _, _, evidence, _ = writing_review_messages('核对', [segment], sources)
        self.assertEqual([s['citation'] for s in evidence], ['S1', 'S2'])
        self.assertTrue(all(s['text'] == text for s in evidence))
        wire = writing.encoded(evidence)
        self.assertIn('2026-11-01', wire)
        self.assertIn('2026-11-02', wire)

    def test_validated_table_context_is_preserved_without_promoting_raw_row_authority(self):
        semantics = dict(context_scope='bound_row', relation_status='header_relation_uncertain',
            display=dict(captions=['本期记录'], target_row=dict(cells=[dict(label='数值(mmol/L)', value='4')]),
                context_rows=[dict(cells=[dict(label='时点', value='复查')])],
                linked_footnotes=['同单位比较'], whole_table_footnotes=['空值不代表否定']))
        canonical = dict(source_ref='host-row', source_type='table_row',
            structural_ref=dict(table_context_binding=deepcopy(semantics)))
        sources = dict(S1=dict(source_kind='reference', source_ref='host-row', text='复查 4', source=canonical))
        segment = dict(text='复查为4。[S1]', evidence_refs=['S1'], missing_check_ids=[])
        _, _, evidence, _ = writing_review_messages('核对', [segment], sources)
        self.assertEqual(evidence[0]['table_semantics'], semantics)

    def test_proof_keeps_target_and_every_complete_scope_unit(self):
        from app.services.material_blocks.record_writing import proof_projection
        materials = [original('甲项登记原文。', 'u1', 'r1'), original('乙项登记原文。', 'u2', 'r2')]
        e = engine(materials)
        body = dict(check_id='S3', target='目标日期', search_terms=['目标日期'],
            reading_scope=e.manifest['manifest_id'], matches=[])
        proof = proof_projection(body, materials, e.source_claims, e.manifest['manifest_id'])
        segment = dict(text='目标日期尚未核实。[S3]', evidence_refs=[], missing_check_ids=['S3'])
        _, _, evidence, messages = writing_review_messages('核对', [segment], dict(S3=proof))
        self.assertEqual(evidence[0]['text'], proof['text'])
        frozen = json.loads(evidence[0]['text'])
        self.assertEqual(frozen['receipt']['target'], '目标日期')
        self.assertEqual(len(frozen['scope_context']), 2)
        self.assertEqual([s['text'] for s in frozen['scope_context']], [m['text'] for m in materials])
        self.assertIn('scope_context', messages[1]['content'])


@unittest.skipUnless((R7_ROOT / 'readback.json').is_file(), 'sealed private R7 fixture is unavailable')
class FrozenW1SupportDetailTests(unittest.TestCase):
    """Host contract regression only; does not claim a new real semantic review."""
    @classmethod
    def setUpClass(cls):
        raw = (R7_ROOT / 'readback.json').read_bytes()
        if hashlib.sha256(raw).hexdigest() != R7_READBACK_SHA256:
            raise AssertionError('sealed R7 readback hash mismatch')
        cls.saved = json.loads(raw)['parsed_results']['output_object_json']['record_writing']

    def exercise_frozen(self, number, *, unsupported=False, omit_tail=False, inference=False):
        frozen = next(s for s in self.saved['segments'] if s['segment_id'] == f'segment-{number}')
        e = engine([original('仅用于隔离预算和传输替身的合成占位。')])
        prose(e, '活动背景\n' + frozen['text'])
        own = {r: deepcopy(self.saved['sources'][r]) for r in frozen['evidence_refs']}
        e.sources = deepcopy(own)
        def source(alias, *, input_refs=None):
            self.assertIsNone(input_refs)
            canonical = own[alias]['source']
            return dict(source_kind=own[alias]['source_kind'], source_ref=canonical['source_ref'],
                text=canonical['excerpt'], source=deepcopy(canonical))
        e.source = Mock(side_effect=source)
        # Physical completeness belongs to the sealed R7 source owner, not to
        # this synthetic transport. This test exercises A2 on the exact text.
        e.require_atomic_review = Mock()
        def change(raw, payload):
            assertion = raw['support_details'][0]['assertions'][0]
            if unsupported:
                assertion.update(verdict='unsupported', reason='冻结参照确认本句有自身引用未完整支持的论断。')
            if omit_tail:
                assertion['text'] = frozen['text'][:max(1, len(frozen['text']) // 2)]
            if inference:
                assertion['inference'] = dict(premises='冻结参照接受的本句自身原文前提。',
                    boundary='仅作冻结参照已接受的有限推论，不增加患者事件或诊断。')
        install_detailed_model(e, change)
        e.review_prose()
        # Do not let assertion diagnostics print frozen patient text.
        self.assertTrue(claims(e)[0]['text'] == frozen['text'], 'sealed candidate must remain unchanged')
        return e

    def test_four_frozen_negative_sentences_are_not_unconditionally_credited(self):
        for number in (26, 28, 30, 48):
            with self.subTest(segment_number=number, response='semantic_gap'):
                e = self.exercise_frozen(number, unsupported=True)
                self.assertEqual(claims(e)[0]['status'], 'flagged')
                self.assertNotEqual(claims(e)[0]['review_receipt']['verdict'], 'supported')
            with self.subTest(segment_number=number, response='partial_coverage'):
                e = self.exercise_frozen(number, omit_tail=True)
                self.assertEqual(claims(e)[0]['status'], 'unreviewed')

    def test_five_frozen_positive_sentences_keep_credit_including_finite_inference(self):
        for number in (3, 5, 10, 38, 45):
            with self.subTest(segment_number=number):
                e = self.exercise_frozen(number, inference=number == 45)
                self.assertEqual(claims(e)[0]['status'], 'verified')


if __name__ == '__main__':
    unittest.main()
