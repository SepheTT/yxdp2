"""Synthetic reproductions of b6c4c89e / d812f254; no patient data or models."""
import json
import unittest

from tests.support import test_env  # noqa: F401
from app.services.table_finding_evidence import (
    _quote_supported, child_basis, delivered_quote_basis, record_basis,
)
from app.services.evidence_floor_service import audit_evidence_floor, original_records
from app.services.common_result_exit_service import submit_result


INPUT = ('药品行：阿托伐他汀钙片，口服，每次20 mg，qn\n'
         '药品行：奥美拉唑肠溶胶囊，口服，每次20 mg，qd\n'
         '诊断行：胃食管反流病；高血压病1级；高胆固醇血症')
QUOTE = '阿托伐他汀钙片…每次20 mg，qn'
TEXT = ('总体结论：合理\n\n1. NSAIDs 联用 PPI 胃保护指征\n'
        '- 结论：未用NSAIDs，本项不适用。\n'
        '- 理由：本次药品清单没有NSAIDs。\n'
        '- 依据：本次审核对象原文——药品行：“' + QUOTE + '”'
        '“奥美拉唑肠溶胶囊…每次20 mg，qd”；诊断行：'
        '“胃食管反流病；高血压病1级；高胆固醇血症”。\n'
        '- 说明：不据此判定PPI不合理。')


def source(excerpt, ref='s', doc='d'):
    return dict(source_ref=ref, document_id=doc, document_name='规范.pdf',
                page_no=2, excerpt=excerpt, origin_run_id='run')


class OrderedQuoteTests(unittest.TestCase):
    def test_all_ellipsis_spellings(self):
        for separator in ('…', '……', '...'):
            with self.subTest(separator=separator):
                self.assertTrue(_quote_supported(QUOTE.replace('…', separator), INPUT))

    def test_every_segment_must_match(self):
        for quote in ('阿托伐他汀钙片…不存在的原文', '不存在的原文…每次20 mg，qn',
                      '阿托伐他汀钙片…每次40 mg，qn', '阿托伐他汀钙片…每次20 mg，qn…伪造内容'):
            self.assertFalse(_quote_supported(quote, INPUT), quote)

    def test_reversed_and_repeated_segments_rejected(self):
        for quote in ('每次20 mg，qn…阿托伐他汀钙片', '阿托伐他汀钙片…阿托伐他汀钙片'):
            self.assertFalse(_quote_supported(quote, INPUT))

    def test_short_segments_require_exact_text(self):
        self.assertFalse(_quote_supported('阿托伐他汀钙片…qn伪造', INPUT))
        self.assertFalse(_quote_supported('……', INPUT))

    def test_existing_typography_tolerance_per_segment(self):
        self.assertTrue(_quote_supported('对兰索拉唑过敏者禁用…推荐口服剂量为15mg·d⁻¹',
            '(1)对兰索拉唑过敏者禁用；其他说明；推荐口服剂量为15 mg·d^{-1}'))

    def test_source_parts_must_be_in_order_in_one_excerpt(self):
        for quote, ok in (('禁用条件…推荐剂量15mg', True), ('推荐剂量15mg…禁用条件', False),
                          ('禁用条件…推荐剂量30mg', False)):
            basis, rejected = child_basis('依据：《规范.pdf》第2页：“'+quote+'”',
                [source('禁用条件；其他说明；推荐剂量15mg')], 'run')
            self.assertEqual(bool(basis), ok)
            self.assertEqual(bool(rejected), not ok)

    def test_sources_cannot_join_separate_documents_or_reads(self):
        for sources in ([source('禁用条件'), source('推荐剂量15mg', 's2', 'other')],
                        [source('禁用条件'), source('推荐剂量15mg', 's2')]):
            basis, rejected = child_basis('依据：《规范.pdf》第2页：“禁用条件…推荐剂量15mg”', sources, 'run')
            self.assertEqual(basis, [])
            self.assertTrue(rejected)

    def test_same_delivered_window_supports_ordered_parts(self):
        a, b = source('禁用条件'), source('推荐剂量15mg', 's2')
        self.assertEqual([s['source_ref'] for s, _ in delivered_quote_basis(
            '禁用条件…推荐剂量15mg', a, [[a, b]])], ['s', 's2'])
        for windows in ([[a], [b]], [[a, dict(b, document_id='other')]],
                        [[a, dict(b, page_no=3)]], [[b, a]]):
            self.assertEqual(delivered_quote_basis('禁用条件…推荐剂量15mg', a, windows), [])


class ObjectQuoteFloorTests(unittest.TestCase):
    def test_explicit_record_quote_uses_all_segments(self):
        basis = record_basis(original_records(INPUT), '依据：本次审核对象原文——“'+QUOTE+'”')
        self.assertTrue(basis)
        self.assertEqual(basis[0]['quote'], QUOTE)

    def test_forged_segment_cannot_fall_back_to_drug_name(self):
        for quote in ('阿托伐他汀钙片…每次40 mg，qn', '阿托伐他汀钙片…伪造内容'):
            text = '1. 胃保护指征：不适用\n理由：阿托伐他汀钙片为对象用药。\n依据：审核对象原文：“'+quote+'”'
            audit = audit_evidence_floor(text, records=original_records(INPUT))
            self.assertTrue(audit['needs_manual'])
            self.assertEqual(audit['findings'][0]['basis'], [])

    def test_unquoted_explicit_record_uses_same_matcher(self):
        self.assertTrue(record_basis(original_records(INPUT), '审核对象原文：'+QUOTE))
        self.assertEqual(record_basis(original_records(INPUT),
            '审核对象原文：阿托伐他汀钙片…每次40 mg，qn'), [])

    def test_cross_object_splicing_rejected(self):
        objects = [
            {'item_key': 'one', 'rows': [{'row': 1, 'fields': {'原文': '阿托伐他汀钙片，口服，每次20 mg，qn'}}]},
            {'item_key': 'two', 'rows': [{'row': 2, 'fields': {'原文': '奥美拉唑肠溶胶囊，口服，每次40 mg，qd'}}]},
        ]
        text = '1. 检查：不适用\n依据：审核对象原文：“阿托伐他汀钙片…每次40 mg，qd”'
        for obj in objects:
            self.assertTrue(audit_evidence_floor(text, records=original_records(obj))['needs_manual'])
        # Even a wrapper holding both originals cannot create a joined passage.
        self.assertTrue(audit_evidence_floor(text, records=original_records(objects))['needs_manual'])
        wrapped = '\n'.join('对象：'+json.dumps(obj, ensure_ascii=False) for obj in objects)
        self.assertTrue(audit_evidence_floor(text, records=original_records(wrapped))['needs_manual'])

    def test_one_original_passage_can_span_input_lines(self):
        raw = '通用名称：奥美拉唑肠溶胶囊\n用法：口服\n剂量：20 mg\n给药频次：qd\n第3项：计划14天'
        text = ('1. 检查：不适用\n依据：审核对象原文：“通用名称：奥美拉唑肠溶胶囊'
                '……剂量：20 mg 给药频次：qd”“第3项：计划14天”')
        result = submit_result({'output': text}, original_input=raw)
        self.assertFalse(result['trace']['evidence_floor']['needs_manual'])
        from app.services.table_review_export_service import _basis_text
        self.assertIn('审核对象原文', _basis_text(result['trace']['evidence_floor']['findings'][0]['basis']))

    def test_same_frozen_object_can_span_rows_but_not_reverse_them(self):
        obj = {'item_key': 'one', 'rows': [
            {'row': 1, 'fields': {'通用名称': '奥美拉唑肠溶胶囊'}},
            {'row': 2, 'fields': {'剂量': '20 mg', '给药频次': 'qd'}},
        ]}
        quote = '通用名称：奥美拉唑肠溶胶囊…剂量：20 mg，给药频次：qd'
        records = original_records(obj)
        self.assertTrue(record_basis(records, '审核对象原文：“'+quote+'”'))
        self.assertEqual(record_basis(records, '审核对象原文：“剂量：20 mg，给药频次：qd…通用名称：奥美拉唑肠溶胶囊”'), [])

    def test_one_object_table_fields_support_quote(self):
        obj = {'rows': [{'row': 9, 'fields': {'通用名称': '阿托伐他汀钙片', '用法': '口服',
                '剂量': '每次20 mg', '频次': 'qn'}}]}
        self.assertTrue(record_basis(obj, '依据：审核对象原文：“'+QUOTE+'”'))

    def test_single_text_submission_and_summary_verified(self):
        result = submit_result({'output': TEXT}, original_input=INPUT, run_id='run')
        floor = result['trace']['evidence_floor']
        self.assertFalse(floor['needs_manual'])
        self.assertEqual(len(floor['findings']), 2)
        self.assertTrue(all(f['verdict'] == '已核对依据' for f in floor['findings']))
        self.assertTrue(floor['findings'][1]['basis'])
        self.assertEqual(result['output'], TEXT)

    def test_table_and_single_text_share_semantics(self):
        obj = original_records(INPUT)
        self.assertEqual(submit_result({'output': TEXT}, original_input=obj, run_id='run')['trace']['evidence_floor'],
                         submit_result({'output': TEXT}, original_input=INPUT, run_id='run')['trace']['evidence_floor'])

    def test_only_current_input_counts(self):
        for original in (None, '药品行：完全不同的处方'):
            self.assertTrue(submit_result({'output': TEXT}, original_input=original, run_id='run')['trace']['evidence_floor']['needs_manual'])

    def test_out_of_scope_terms_checked(self):
        for verdict in ('不适用', '范围外', '超出审核范围'):
            text = '1. 检查：'+verdict+'\n依据：审核对象原文：“'+QUOTE+'”'
            audit = audit_evidence_floor(text, records=original_records(INPUT))
            self.assertEqual(len(audit['findings']), 1)
            self.assertFalse(audit['needs_manual'])
            self.assertTrue(audit_evidence_floor('1. 检查：'+verdict)['needs_manual'])

    def test_each_finding_needs_its_own_quote(self):
        text = '1. 检查：不适用\n依据：审核对象原文：“'+QUOTE+'”\n2. 另项：范围外'
        audit = audit_evidence_floor(text, records=original_records(INPUT))
        self.assertEqual([f['verdict'] for f in audit['findings']], ['已核对依据', '需人工'])

    def test_source_requirement_never_relaxed(self):
        version = {'skill_config': {'evidence_requirements': [{'item': '胃保护指征', 'require': 'source_text'}]}}
        for verdict in ('不合理', '不适用'):
            text = '1. 胃保护指征：'+verdict+'\n依据：审核对象原文：“'+QUOTE+'”'
            audit = audit_evidence_floor(text, version=version, records=original_records(INPUT))
            self.assertIn('source_text_required', audit['findings'][0]['gap_reasons'])
            text += '\n依据：《规范.pdf》第2页：“禁用条件…推荐剂量15mg”'
            self.assertFalse(audit_evidence_floor(text, version=version, records=original_records(INPUT),
                sources=[source('禁用条件；其他说明；推荐剂量15mg')])['needs_manual'])

    def test_model_manual_conclusion_is_preserved(self):
        text = TEXT.replace('未用NSAIDs，本项不适用', '需人工')
        self.assertTrue(submit_result({'output': text}, original_input=INPUT)['trace']['evidence_floor']['needs_manual'])

    def test_object_quote_does_not_count_as_delivered_source(self):
        text = '1. 检查：不合理\n原文：“'+QUOTE+'”'
        self.assertTrue(audit_evidence_floor(text, records=original_records(INPUT))['needs_manual'])
