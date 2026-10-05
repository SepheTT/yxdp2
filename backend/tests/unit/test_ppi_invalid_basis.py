"""Abbreviated citations must retain delivery provenance and all quoted words."""
import unittest
from dataclasses import replace

from app.services.ppi_io_control import match_delivered_quote
from app.services.table_review_result_contract import GuidelineDelivery
from tests.unit import test_ppi_io_control as io_fixtures


class AbbreviatedQuoteTests(unittest.TestCase):
    # Synthetic clauses reproduce the frozen response's two-fragment shape.
    first = '表1-1列出的PPI治疗适应证'
    middle = '这里是模型省略的表格栏目文字'
    last = '胃食管反流病消化性溃疡以及幽门螺杆菌根除治疗'
    text = first + '，' + middle + '；' + last + '。'

    def test_explicit_ellipsis_returns_full_delivered_span(self):
        self.assertEqual(match_delivered_quote(self.first + '…' + self.last, self.text),
                         (self.text[:-1], 'ordered_fragments'))

    def test_unmarked_table_omission_is_also_locatable(self):
        self.assertEqual(match_delivered_quote(self.first + '；' + self.last, self.text),
                         (self.text[:-1], 'ordered_fragments'))

    def test_format_variants_do_not_require_verbatim_punctuation(self):
        quote = self.first.replace('PPI', 'ＰＰＩ') + '...\n' + self.last
        self.assertEqual(match_delivered_quote(quote, self.text),
                         (self.text[:-1], 'ordered_fragments'))

    def test_fabricated_clause_between_real_fragments_is_rejected(self):
        self.assertIsNone(match_delivered_quote(self.first + '全部其他疾病都必须使用质子泵抑制剂' + self.last, self.text))

    def test_reversed_clauses_are_rejected(self):
        self.assertIsNone(match_delivered_quote(self.last + '…' + self.first, self.text))

    def test_short_scattered_words_are_not_a_locatable_clinical_quote(self):
        self.assertIsNone(match_delivered_quote('表1-1…适应证…反流病…溃疡…根除治疗', self.text))

    def test_omitted_qualifier_is_restored_in_evidence(self):
        text = self.first + '，不适用此类情况；' + self.last
        self.assertEqual(match_delivered_quote(self.first + '…' + self.last, text),
                         (text, 'ordered_fragments'))


class AbbreviatedBasisBindingTests(unittest.TestCase):
    def setUp(self):
        self.fixture = io_fixtures.IOControlTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.f = self.fixture.f
        self.fixture.policy.evidence(AbbreviatedQuoteTests.text)
        self.claim = {'source_ref': self.f.receipt.source_ref,
                      'quote': AbbreviatedQuoteTests.first + '…' + AbbreviatedQuoteTests.last}
        self.f.model['checks'][0].update(verdict='不合理', basis=[self.claim])

    def indication(self, **kwargs):
        return self.fixture.checks(**kwargs)['indication']

    def test_negative_preserved_with_real_host_evidence(self):
        c = self.indication()
        self.assertEqual((c['verdict'], c['basis_status']), ('不合理', '已引用指南'))
        self.assertEqual(c['basis'][0]['quote'], AbbreviatedQuoteTests.text[:-1])
        self.assertIn('basis_quote_ordered_fragments', c['io_repairs'])
        self.assertEqual(c['basis'][0]['document_id'], self.f.receipt.document_id)

    def test_undelivered_document_and_fabrication_still_rejected(self):
        for quote in ['仅在未交付的另一份指南里存在的完整临床建议',
                      AbbreviatedQuoteTests.first + '完全编造的另一疾病治疗建议' + AbbreviatedQuoteTests.last]:
            with self.subTest(quote_length=len(quote)):
                self.claim.update(source_ref='undelivered-document', quote=quote)
                c = self.indication()
                self.assertEqual(c['verdict'], '需人工')
                self.assertEqual(c['basis'], [])
                self.assertIn('invalid_basis_ignored', c['io_repairs'])

    def test_current_item_delivery_is_required(self):
        d = self.f.delivery
        for deliveries in [(), (GuidelineDelivery('other-run', d.item_key, d.registry_id,
                                                  d.source_ref, d.text),),
                            (GuidelineDelivery(d.run_id, 'other-item', d.registry_id,
                                               d.source_ref, d.text),)]:
            with self.subTest(delivery_count=len(deliveries)):
                self.assertEqual(self.indication(deliveries=deliveries)['verdict'], '需人工')

    def test_wrong_number_repaired_only_by_unique_current_delivery(self):
        self.claim['source_ref'] = '[G999]'
        c = self.indication()
        self.assertEqual(c['verdict'], '不合理')
        self.assertIn('basis_source_ref_repaired', c['io_repairs'])
        other = replace(self.f.receipt, source_ref='second-synthetic-ref')
        self.f.registry.get = lambda ref: self.f.receipt if ref == self.f.receipt.source_ref else other if ref == other.source_ref else None
        d = self.f.delivery
        extra = GuidelineDelivery(d.run_id, d.item_key, d.registry_id, other.source_ref, d.text)
        self.assertEqual(self.indication(deliveries=(d, extra))['verdict'], '需人工')

    def test_reason_alone_does_not_mint_basis(self):
        self.f.model['checks'][0].update(reason='已对照表1-1和表1-2，无任何PPI治疗或预防适应证。', basis=[])
        c = self.indication()
        self.assertEqual((c['verdict'], c['basis_status']), ('需人工', '依据未核实'))
