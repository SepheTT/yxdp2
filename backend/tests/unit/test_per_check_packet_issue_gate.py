"""Packet-only partial reference coverage; synthetic originals and real quote gate."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from app.services import per_check_packet_service as packets
from app.services.structured_table_result_service import TableRowAccumulator
from app.services.check_items_contract import digest, LABELS
from tests.unit import test_per_check_packet_shape_object_basis as fixtures


class PacketIssueGateTests(unittest.TestCase):
    def submit(self, code='issue', gaps=None, object_quote=True, reference_quote=True,
               bad_quote=None, sent=True, packet=True, table=False):
        fixture=fixtures.ShapeAndObjectBasis()
        adapter,registry,text,rows=fixture.record_adapter()
        adapter.host.dispatch()
        own=text[:rows[0]['end']]
        registry.delivery_windows['ref'].update(actually_sent=True,sent_ranges=[(0,len(text))])
        reference='Synthetic rule: the submitted value violates this rule.'
        source=dict(source_ref='norm',source_kind='reference',source_role='reference',general_run_id='r',page_no=8)
        registry.prepare_window('norm',start=0,end=len(reference),text=reference,source=source)
        registry.return_window('norm')
        registry.delivery_windows['norm'].update(actually_sent=sent,sent_ranges=[(0,len(reference))] if sent else [])
        check=deepcopy(fixture.resource()['check'])
        check.update(assessed_basis_roles=['object_original','reference_original'],scope_basis_roles=['object_original'])
        snapshot=dict(adapter.snapshot,checks=[check],check_ids=[check['check_id']])
        if table:snapshot['object_collection']='table_objects'
        snapshot['snapshot_hash']=digest(snapshot)
        acc=TableRowAccumulator(registry=registry,run_id='r',item_contract=dict(object_collection=snapshot['object_collection'],checks=[check]))
        acc.item_snapshot=snapshot
        frozen_object = None
        if table:
            frozen_object = {'check_fields': {check['check_id']: ['数量']}} if packet else {}
        acc.item_input=SimpleNamespace(conn=None,context={},delivery=None,input_gaps=list(gaps or []),
            packet_scope=packet,object_scope=dict(snapshot=snapshot),frozen_object=frozen_object)
        acc.item_revalidate=lambda:None
        cells=dict(object_id='a',check_id=check['check_id'],conclusion_code=code,conclusion='synthetic judgement',reason='【'+LABELS[code]+'】synthetic judgement',recommendation='verify synthetic rule')
        basis=[]
        if object_quote:basis.append(dict(source_ref='ref',quote=own))
        if reference_quote:basis.append(dict(source_ref='norm',quote=bad_quote or reference))
        args=dict(columns=packets.COLUMNS,start_row=0,rows=[dict(cells=cells,basis=basis)])
        with patch('app.services.check_items_contract.authorize_source',return_value=None):
            receipt=acc._append_items(args)
        self.assertTrue(receipt['ok'])
        return acc.item_rows['a',check['check_id']]

    def test_issue_survives_only_partial_reference_coverage(self):
        for gaps in (['packet_reference_incomplete_section'],['read_limit'],['packet_reference_incomplete_section','read_limit']):
            for table in (False,True):
                with self.subTest(gaps=gaps,table=table):
                    item=self.submit(gaps=gaps,table=table)
                    self.assertEqual(item['conclusion_code'],'issue')
                    self.assertNotIn('input_gap',item['gap_reasons'])

    def test_partial_reference_still_blocks_no_concern_and_not_applicable(self):
        for code in ('no_concern','not_applicable','out_of_scope'):
            with self.subTest(code=code):
                item=self.submit(code=code,gaps=['packet_reference_incomplete_section'])
                self.assertEqual(item['conclusion_code'],'manual_required')
                self.assertIn('input_gap',item['gap_reasons'])

    def test_other_gaps_and_mixed_gaps_still_block_issue(self):
        for gap in ('packet_reference_unavailable','packet_object_original_missing','packet_context_ambiguous','packet_context_read_limit','unknown_future_gap'):
            with self.subTest(gap=gap):
                item=self.submit(gaps=['packet_reference_incomplete_section',gap])
                self.assertEqual(item['conclusion_code'],'manual_required')
                self.assertIn('input_gap',item['gap_reasons'])

    def test_missing_object_or_reference_cannot_use_partial_coverage_exception(self):
        for field,expected in (('object_quote','object_original_basis_missing'),('reference_quote','reference_original_basis_missing')):
            with self.subTest(field=field):
                item=self.submit(gaps=['packet_reference_incomplete_section'],**{field:False})
                self.assertEqual(item['conclusion_code'],'manual_required')
                self.assertIn(expected,item['gap_reasons'])
                self.assertIn('input_gap',item['gap_reasons'])

    def test_fabricated_and_unsent_reference_still_rejected(self):
        for kwargs in (dict(bad_quote='Fabricated rule'),dict(sent=False)):
            with self.subTest(kwargs=kwargs):
                item=self.submit(gaps=['packet_reference_incomplete_section'],**kwargs)
                self.assertEqual(item['conclusion_code'],'manual_required')
                self.assertIn('citation_rejected',item['gap_reasons'])
                self.assertEqual(item['rejected_citations'][0]['code'],'quote_not_actually_sent')

    def test_legacy_table_gap_semantics_unchanged(self):
        item=self.submit(packet=False,table=True,gaps=['packet_reference_incomplete_section'])
        self.assertEqual(item['conclusion_code'],'manual_required')
        self.assertIn('input_gap',item['gap_reasons'])

    def test_prompt_allows_supported_issue_but_never_negative_inference_from_unread(self):
        resource=fixtures.ShapeAndObjectBasis().resource()
        resource['input']['gaps']=['packet_reference_incomplete_section']
        resource['input']['reference_preparation']=dict(incomplete_section=True,stop_reason='read_limit')
        message=packets.messages(resource)[0]['content']
        self.assertNotIn('缺资料或原文不完整须需人工',message)
        self.assertIn('issue',message)
        self.assertIn('不能据未读部分判no_concern',message)
        self.assertIn('object_original',message)
